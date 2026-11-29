import os
import re
from contextlib import closing, suppress
from pathlib import Path
from time import monotonic
from typing import Callable
from urllib.parse import urlsplit

from PyQt5.QtCore import QIODevice, QLockFile, QSaveFile
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ChunkedEncodingError, HTTPError, RequestException, Timeout

from ..components.ProgressInfoBar import ProgressBarThread
from ..sub_interfaces.lms.common import format_size
from .lms_download_resume import DownloadCheckpoint, PartialDownload, download_identity, without_attachment_signature


_STRONG_ETAG = re.compile(r'"[\x21\x23-\x7e\x80-\xff]*"')
_CONTENT_RANGE = re.compile(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", re.IGNORECASE)
_ATTACHMENT_BLOB = re.compile(r"/api/uploads/[0-9]+/blob/?$")
_DOWNLOAD_TIMEOUT = (10, 20)  # 连接超时、读取空闲超时，单位为秒。
_CHECKPOINT_INTERVAL = 8 * 1024 * 1024
_PROGRESS_INTERVAL = 0.1


class _DownloadCanceledError(Exception):
    """用于在下载线程内部区分主动取消下载。"""


class _IncompleteDownload(OSError):
    """服务器在返回剩余字节前结束了传输。"""


_INTERRUPTED = (ChunkedEncodingError, RequestsConnectionError, Timeout, _IncompleteDownload)


def _identity_encoding(response):
    return response.headers.get("Content-Encoding", "").strip().lower() in ("", "identity")


def _body_size(response):
    raw = response.headers.get("Content-Length", "")
    if response.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]+", raw):
        return None
    return int(raw)


class LMSFileDownloadThread(ProgressBarThread):
    # 强制终止会跳过 finally 并让当前进程一直持有目标文件的锁。
    cooperative_stop_only = True

    def __init__(self, session, url: str, output_path: str, file_label: str, parent=None,
                 *, account_id: str = "", replay_file_key: str | None = None):
        super().__init__(parent)
        self.session = session
        self.url = url
        self.output_path = output_path
        self.file_label = file_label
        self.replay_file_key = replay_file_key
        self.account_id = account_id
        self._next_progress_update = 0.0

    def run(self):
        try:
            if not self.output_path or not self.output_path.strip():
                raise ValueError(self.tr("下载路径为空"))
            if not os.path.isabs(self.output_path):
                raise ValueError(self.tr("下载路径不是绝对路径: {0}").format(self.output_path))

            destination = Path(self.output_path).resolve()
            source = download_identity(self.url, self.replay_file_key, self.account_id)
            partial = PartialDownload(destination, source)
            lock = QLockFile(str(partial.lock_path))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                if lock.error() == QLockFile.LockFailedError:
                    raise OSError(self.tr("该路径已有下载任务"))
                raise OSError(self.tr("无法在保存目录创建下载锁"))

            try:
                self.titleChanged.emit(self.tr("正在下载附件"))
                self.messageChanged.emit(self.tr("准备下载：{0}").format(self.file_label))
                self.maximumChanged.emit(100)
                self.progressChanged.emit(0)
                self._download(destination, partial)
            finally:
                lock.unlock()

            self.progressChanged.emit(100)
            self.messageChanged.emit(self.tr("下载完成"))
            self.hasFinished.emit()
        except _DownloadCanceledError:
            self.canceled.emit()
        except Exception as error:
            self.error.emit(self.tr("下载失败"), str(error))
            self.canceled.emit()

    def _check_canceled(self):
        if not self.can_run:
            raise _DownloadCanceledError()

    def _download(self, destination: Path, partial: PartialDownload):
        checkpoint = partial.read()
        if checkpoint and not _STRONG_ETAG.fullmatch(checkpoint.etag):
            checkpoint = None
        headers = {"Accept-Encoding": "identity"}
        try:
            while checkpoint:
                self._check_canceled()
                resume_headers = headers | {
                    "Range": f"bytes={checkpoint.offset}-",
                    "If-Range": checkpoint.etag,
                }
                with closing(self.session.get(
                    self.url, headers=resume_headers, stream=True, timeout=_DOWNLOAD_TIMEOUT,
                )) as response:
                    self._check_canceled()
                    if response.status_code == 206:
                        stop = self._range_stop(response, checkpoint)
                        if stop is not None:
                            checkpoint = self._write_partial(response, destination, partial, checkpoint, stop)
                            if checkpoint is None:
                                return
                            continue
                    partial_response = response.status_code == 200 and "Content-Range" in response.headers
                    if response.status_code not in (206, 416) and not partial_response:
                        self._download_full(response, destination, partial, checkpoint)
                        return
                break

            self._check_canceled()
            with closing(self.session.get(
                self.url, headers=headers, stream=True, timeout=_DOWNLOAD_TIMEOUT,
            )) as response:
                self._check_canceled()
                self._download_full(response, destination, partial, checkpoint)
        except Exception:
            if not self.can_run:
                with suppress(OSError):
                    partial.discard()
                raise _DownloadCanceledError() from None
            raise

    def _response_identities(self, response) -> tuple[str, ...]:
        url = response.url
        exact = download_identity(url, self.replay_file_key)
        if not self.replay_file_key and response.history and _ATTACHMENT_BLOB.search(urlsplit(self.url).path):
            unsigned = without_attachment_signature(url)
            if unsigned != url:
                # 尚未使用签名归一化的检查点仍可按原响应地址验证。
                return download_identity(unsigned), exact
        return (exact,)

    def _range_stop(self, response, checkpoint: DownloadCheckpoint) -> int | None:
        if (
            not _identity_encoding(response)
            or response.headers.get("ETag") != checkpoint.etag
            or checkpoint.response_identity not in self._response_identities(response)
            or response.headers.get("Content-Type", "").lower().startswith("multipart/byteranges")
        ):
            return None
        match = _CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
        if not match:
            return None
        try:
            start, end, size = map(int, match.groups())
        except ValueError:
            # 超长的数字字段也会被 int() 拒绝。
            return None
        if size != checkpoint.size or start != checkpoint.offset or not start <= end < size:
            return None
        stop = end + 1
        length = _body_size(response)
        return stop if length is None or length == stop - start else None

    def _download_full(self, response, destination: Path, partial: PartialDownload,
                       previous: DownloadCheckpoint | None):
        try:
            response.raise_for_status()
        except HTTPError as error:
            # 关闭响应前读取服务端错误文本。
            try:
                body = response.json()
            except (ValueError, RequestException):
                body = None
            message = body.get("msg") if isinstance(body, dict) else None
            if message:
                raise OSError(message) from error
            raise
        if response.status_code != 200 or "Content-Range" in response.headers:
            raise OSError(self.tr("未收到完整下载响应"))

        identity_encoding = _identity_encoding(response)
        size = _body_size(response) if identity_encoding else None
        etag = response.headers.get("ETag", "")
        response_identities = self._response_identities(response) if _STRONG_ETAG.fullmatch(etag) else ()
        partial.discard()
        if (
            identity_encoding
            and previous is not None
            and etag == previous.etag
            and previous.response_identity in response_identities
        ):
            if size is not None and size != previous.size:
                raise OSError(self.tr("服务器返回的文件大小与已下载版本不符"))
            size = previous.size

        if size and response_identities and partial.claim():
            checkpoint = DownloadCheckpoint(partial.source, response_identities[0], etag, size, 0)
            self._write_partial(response, destination, partial, checkpoint, size)
        else:
            self._write_full(response, destination, size)

    def _write_full(self, response, destination: Path, size: int | None):
        output = QSaveFile(str(destination))
        if not output.open(QIODevice.WriteOnly):
            raise OSError(output.errorString())
        try:
            self._write_chunks(response, output, size, offset=0)
            if not output.flush():
                raise OSError(self.tr("未能完整写入下载文件：{0}").format(output.errorString()))
            self._check_canceled()
            if not output.commit():
                raise OSError(output.errorString())
        finally:
            if output.isOpen():
                output.cancelWriting()
                output.commit()

    def _write_partial(self, response, destination: Path, partial: PartialDownload,
                       checkpoint: DownloadCheckpoint, stop: int) -> DownloadCheckpoint | None:
        keep_partial = False
        write_error = None
        saved = None
        try:
            with partial.open(checkpoint.offset) as output:
                def save_checkpoint() -> DownloadCheckpoint | None:
                    return partial.record(checkpoint, output)

                try:
                    self._write_chunks(
                        response, output, checkpoint.size, checkpoint.offset, stop=stop, save_checkpoint=save_checkpoint,
                    )
                except _INTERRUPTED as error:
                    write_error = error
                self._check_canceled()
                if write_error is not None or stop < checkpoint.size:
                    saved = save_checkpoint()
                else:
                    output.flush()
                    os.fsync(output.fileno())

            self._check_canceled()
            if write_error is not None:
                if saved is not None:
                    keep_partial = True
                    raise _IncompleteDownload(self.tr("连接中断。重新保存到同一路径可继续下载。")) from write_error
                raise write_error
            if stop < checkpoint.size:
                if saved is None or saved.offset != stop:
                    raise OSError(self.tr("未能保存下载进度"))
                keep_partial = True
                return saved

            if destination.exists():
                if not destination.is_file() or not os.access(destination, os.W_OK):
                    raise PermissionError(self.tr("无法覆盖只读文件"))
                partial.data_path.chmod(destination.stat().st_mode & 0o777)
            self._check_canceled()
            os.replace(partial.data_path, destination)
            return None
        finally:
            if not keep_partial:
                with suppress(OSError):
                    partial.discard()

    def _write_chunks(self, response, output, size: int | None, offset: int,
                      *, stop: int | None = None,
                      save_checkpoint: Callable[[], DownloadCheckpoint | None] | None = None):
        downloaded = offset
        next_checkpoint = offset + _CHECKPOINT_INTERVAL
        if stop is None:
            stop = size
        self.progressPaused.emit(not size)
        if offset:
            self._show_progress(downloaded, size)
        for chunk in response.iter_content(chunk_size=8192):
            self._check_canceled()
            if not chunk:
                continue
            downloaded += len(chunk)
            if stop is not None and downloaded > stop:
                raise OSError(self.tr("收到的数据超出预期范围"))
            if output.write(chunk) != len(chunk):
                raise OSError(self.tr("未能完整写入下载文件"))
            if save_checkpoint is not None and stop is not None and next_checkpoint <= downloaded < stop:
                save_checkpoint()
                next_checkpoint = downloaded + _CHECKPOINT_INTERVAL
            self._show_progress(downloaded, size)

        self._check_canceled()
        if stop is not None and downloaded != stop:
            raise _IncompleteDownload(self.tr("下载中断，文件未接收完整"))

    def _show_progress(self, downloaded: int, size: int | None):
        now = monotonic()
        if downloaded != size and now < self._next_progress_update:
            return
        self._next_progress_update = now + _PROGRESS_INTERVAL
        if size:
            self.progressChanged.emit(downloaded * 100 // size)
            self.messageChanged.emit(self.tr("{0} / {1}").format(format_size(downloaded), format_size(size)))
        else:
            self.messageChanged.emit(self.tr("已下载 {0}").format(format_size(downloaded)))
