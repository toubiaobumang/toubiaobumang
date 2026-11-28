"""Publish reports without treating a source file as a writable destination.

Only this version's unedited report for the same producer, root and destination
can be explicitly replaced. The marker is a format/integrity check, not a
security signature. Legacy, copied, edited and linked reports are refused.

Exclusive publication protects a new destination; a sibling lock serializes
these tools' replacements, with identity/content revalidation before atomic
rename. As with the scanners, the directory must not be renamed or edited by
an unrelated process during the run. A crash may leave a .lock or temp file;
never remove an existing lock automatically.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


MARKER = "_report_metadata"


class ReportOutputError(ValueError):
    """The requested destination cannot safely receive a report."""


def payload_digest(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ReportOutput:
    def __init__(self, output: str, root: Path, producer: str, replace: bool = False):
        requested = Path(output).expanduser()
        # Resolve directory aliases, but never follow the destination symlink.
        self.path = requested.parent.resolve() / requested.name
        self.marker = {"format_version": 1, "producer": producer,
                       "scan_root": str(root), "output_path": str(self.path)}
        self.old_signature = None
        self.sources = []
        if self.path.exists() or self.path.is_symlink():
            if not replace:
                raise ReportOutputError(f"Output already exists; choose a new path: {self.path}. "
                                        "Use --replace-report only for this tool's own unchanged report.")
            self.old_signature = self._read_report_signature()

    def _read_report_signature(self):
        st = self.path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ReportOutputError(f"Refusing linked or non-regular report output: {self.path}")
        raw = self.path.read_bytes()
        try:
            data = json.loads(raw)
            metadata = data.pop(MARKER)
            expected = dict(self.marker, payload_sha256=payload_digest(data))
            if metadata != expected:
                raise ValueError("report metadata/content differs")
        except (ValueError, KeyError, AttributeError, TypeError) as error:
            raise ReportOutputError(f"Not this tool's unchanged report at this location: {self.path}") from error
        # Also compare content at publication, not just mtime or pathname.
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns,
                st.st_ctime_ns, hashlib.sha256(raw).hexdigest())

    def skip_report(self, path: Path) -> bool:
        """Exclude only the explicit old report; refuse every other alias."""
        if self.old_signature is not None and path == self.path:
            return True
        st = path.stat()
        if self.old_signature is not None and (st.st_dev, st.st_ino) == self.old_signature[:2]:
            raise ReportOutputError(f"Output aliases a scanned source: {path}")
        self.sources.append(path)
        return False

    def _check_destination(self):
        if self.old_signature is None:
            if self.path.exists() or self.path.is_symlink():
                raise ReportOutputError(f"Output appeared during scan; refusing overwrite: {self.path}")
            return
        if self._read_report_signature() != self.old_signature:
            raise ReportOutputError(f"Report changed during scan; refusing replacement: {self.path}")
        # Recheck links in case a scanned pathname changed after enumeration.
        for source in self.sources:
            if source.exists() and source.samefile(self.path):
                raise ReportOutputError(f"Output aliases a scanned source: {source}")

    def write(self, data: dict):
        document = dict(data)
        document[MARKER] = dict(self.marker, payload_sha256=payload_digest(data))
        content = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.path.with_name(f".{self.path.name}.lock")
        try:
            lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as error:
            raise ReportOutputError(f"Report output is locked; inspect before retrying: {lock}") from error
        temporary = None
        try:
            os.close(lock_fd)
            self._check_destination()
            fd, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            self._check_destination()
            if self.old_signature is None:
                # Unlike rename/replace, link fails if ANY destination appeared.
                os.link(temporary, self.path)
            else:
                os.replace(temporary, self.path)
                temporary = None
        finally:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)
            lock.unlink()
