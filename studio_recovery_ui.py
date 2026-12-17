"""Loopback-only project recovery workflow, including failed-to-open projects."""
import argparse
from pathlib import Path
import sqlite3
import threading

from studio import StudioError, require
from studio_recovery import auto_checkpoints, recover


class RecoveryWorkspace:
    def __init__(self, source):
        self.root = Path(source).resolve(strict=True)
        self.media = self.root / "assets"
        require(self.media.is_dir() and not self.media.is_symlink(),
                "Choose a Studio project folder with its original Assets directory.")
        self._active = threading.Lock()

    def _rows(self):
        try:
            return auto_checkpoints(self.root)
        except OSError as error:
            raise StudioError("The automatic checkpoints are not accessible. Check file permissions.") from error

    def listing(self):
        rows = self._rows()
        return {"project": self.root.name, "checkpoints": [
            {"revision": row["revision"]} for row in rows
        ]}

    def restore(self, request):
        require(set(request) == {"revision"} and type(request["revision"]) is int
                and 0 <= request["revision"] <= (2**32 - 1), "Select a listed revision.")
        revision = request["revision"]
        require(self._active.acquire(blocking=False), "A recovery is busy. Wait before trying again.")
        try:
            rows = self._rows()
            row = next((r for r in rows if r["revision"] == revision), None)
            require(row is not None, "That checkpoint is no longer listed. Refresh the list.")
            destination = self.root.with_name(f"{self.root.name}-recovered-r{revision}")
            try:
                receipt = recover(self.media, row["path"], destination, expected_revision=revision)
            except FileExistsError as error:
                raise StudioError("The recovered project folder already exists. Nothing was overwritten.") from error
            except FileNotFoundError as error:
                raise StudioError("A checkpoint or its original media is missing. Nothing was recovered.") from error
            except (OSError, sqlite3.Error) as error:
                raise StudioError("Recovery could not read or write verified data. Check free disk space and file permissions.") from error
            return {"revision": receipt["revision"], "project": destination.name,
                    "assets": receipt["assets"], "original_unchanged": True}
        finally:
            self._active.release()


def main():
    from professional import make_server

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Original project folder (its database need not open)")
    parser.add_argument("--port", type=int, default=0, help="Loopback port, or 0 to choose one")
    args = parser.parse_args()
    try:
        work = RecoveryWorkspace(args.project)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    server = make_server(work, None, args.port, recovery_only=True)
    print(f"http://127.0.0.1:{server.server_port}/recovery", flush=True)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
