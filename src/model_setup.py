"""Download and verification of the local recognition and diarization models."""
from __future__ import annotations

import hashlib
import os
import tarfile
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, cast

import core


def ensure_diarization_runtime(models_dir: Path, manifest: core.ModelManifest, offline: bool = False) -> None:
    """Install only pinned archive members, preserving the vendor's local layout."""
    spec = manifest.get("diarization", {}).get("runtime")
    if not spec:
        return
    target = models_dir / spec["directory"]
    def ready() -> bool:
        for item in spec["members"]:
            path = target / item["path"]
            if "symlink" in item:
                if not path.is_symlink() or os.readlink(path) != item["symlink"]:
                    return False
            elif (path.is_symlink() or not path.is_file() or path.stat().st_size != item["size"]
                  or core.digest_file(path) != item["sha256"]
                  or (item.get("executable") and not os.access(path, os.X_OK))):
                return False
        return True
    # Always check executable/library hashes, even without --verify-models.
    if ready():
        return
    if offline:
        raise core.AppError("Nemotron 3 runtime is missing or damaged. Run ./scribe.sh --setup online first.")
    archive_path = models_dir / spec["archive"]
    archive_item = next(i for i in manifest["files"] if i["path"] == spec["archive"])
    if core.digest_file(archive_path) != archive_item["sha256"]:
        raise core.AppError("Nemotron 3 runtime archive is damaged. Run --setup --verify-models to download it again.")
    core.say("Preparing the local Nemotron 3 runtime...")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nemo-install-", dir=target.parent) as tmp:
        stage = Path(tmp) / "runtime"
        stage.mkdir()
        # A static allowlist avoids tar extraction paths, link traversal, devices,
        # and permissions from the downloaded archive. Unlisted members are ignored.
        with tarfile.open(archive_path, "r:*") as archive:
            for item in spec["members"]:
                relative = Path(item["path"])
                if relative.is_absolute() or ".." in relative.parts:
                    raise core.AppError("Invalid runtime member path in the model manifest.")
                member = archive.getmember(spec["archive_root"] + "/" + relative.as_posix())
                path = stage / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                if "symlink" in item:
                    link = item["symlink"]
                    if (not member.issym() or member.linkname != link or Path(link).is_absolute()
                            or not (path.parent / link).resolve().is_relative_to(stage.resolve())):
                        raise core.AppError("Unexpected runtime archive link.")
                    path.symlink_to(link)
                else:
                    if not member.isfile() or member.size != item["size"]:
                        raise core.AppError("Unexpected runtime archive contents.")
                    # isfile() is checked above; extractfile returns None only for other member types.
                    with cast(IO[bytes], archive.extractfile(member)) as src, path.open("wb") as out:
                        while block := src.read(4 * 1024 * 1024):
                            out.write(block)
                    if core.digest_file(path) != item["sha256"]:
                        raise core.AppError("Extracted runtime SHA-256 verification failed.")
                    path.chmod(0o755 if item.get("executable") else 0o644)
        previous = None
        if target.exists() or target.is_symlink():
            previous = target.with_name(target.name + ".previous-" + uuid.uuid4().hex)
            os.replace(target, previous)
        try:
            os.replace(stage, target)
        except OSError:
            if previous is not None:
                os.replace(previous, target)
            raise
        if previous is not None:
            core.say(f"  Previous runtime preserved at {previous}")


class ModelRedirectHandler(urllib.request.HTTPRedirectHandler):
    """A gated model token belongs to the initial HF request, never its CDN redirect."""
    def redirect_request(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str,
                         headers: HTTPMessage, newurl: str) -> urllib.request.Request | None:
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header("Authorization")
        return redirected


def ensure_whisperx_tokenizers(models_dir: Path, manifest: core.ModelManifest, offline: bool) -> None:
    spec = manifest.get("whisperx", {}).get("nltk")
    if not spec:  # ty: ignore[redundant-condition]  # test manifests omit whisperx.nltk
        return
    target = models_dir / spec["directory"]
    missing = [i for i in spec["members"] if not (target / i["path"]).is_file()
               or core.digest_file(target / i["path"]) != i["sha256"]]
    if not missing:
        private_directories(target, spec["members"])
        return
    if offline:
        raise core.AppError("WhisperX tokenizer data is missing or damaged. Run --setup online first.")
    archive_path = models_dir / spec["archive"]
    item = next(i for i in manifest["files"] if i["path"] == spec["archive"])
    if core.digest_file(archive_path) != item["sha256"]:
        raise core.AppError("WhisperX tokenizer archive is damaged. Run --setup --verify-models.")
    with zipfile.ZipFile(archive_path) as archive:
        for item in missing:
            relative = Path(item["path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise core.AppError("Invalid tokenizer path in the model manifest.")
            data = archive.read(item["archive_member"])
            if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise core.AppError("WhisperX tokenizer SHA-256 verification failed.")
            dest = target / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".punkt-", dir=dest.parent)
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
                Path(temporary).chmod(0o644)
                os.replace(temporary, dest)
            finally:
                Path(temporary).unlink(missing_ok=True)
    private_directories(target, spec["members"])


def private_directories(target: Path, members: list[core.ArchiveMember]) -> None:
    """Clear group and world write on the folders from target down to each member.

    NLTK refuses a data folder that another account could write to, and a umask of 002,
    the Ubuntu default, creates folders that way.
    """
    folders = {target}
    for item in members:
        folders.update(parent for parent in (target / item["path"]).parents if parent.is_relative_to(target))
    for folder in sorted(folders):
        mode = folder.stat().st_mode & 0o7777
        if mode & 0o022:
            try:
                folder.chmod(mode & ~0o022)
            except OSError as exc:
                raise core.AppError(f"Cannot remove group and world write permission from {folder}: {exc.strerror}. "
                                    "NLTK refuses tokenizer data that another account could change. "
                                    "Make the folder yours (or run chmod go-w on it), then run ./scribe.sh again.") from None


def model_groups(transcription_model: str, diarization_model: str) -> set[str]:
    """The manifest groups a local run with these models needs."""
    groups = {"mlx" if transcription_model == "mlx" else "whisperx", diarization_model}
    if transcription_model == core.ALL_MODE:
        groups.add("mlx")
    return groups


def missing_download_size(models_dir: Path, *, transcription_model: str = "whisperx",
                          diarization_model: str = "nemotron") -> int:
    """Bytes the next run would download: the selected files that are absent or have the wrong size."""
    if transcription_model == core.ONLINE_MODE:
        return 0
    groups = model_groups(transcription_model, diarization_model)
    current = core.require_platform()
    total = 0
    for item in core.model_manifest()["files"]:
        target = models_dir / item["path"]
        if item.get("group") and item["group"] not in groups:
            continue
        if "platform" in item and item["platform"] != current:
            continue  # another platform's native runtime
        if not target.is_file() or target.stat().st_size != item["size"]:
            total += item.get("download_size", item["size"])
    return total


def ensure_models(models_dir: Path, offline: bool = False, verify: bool = False, *,
                  transcription_model: str = "whisperx", diarization_model: str = "nemotron") -> None:
    if transcription_model == core.ONLINE_MODE:
        return
    manifest = core.model_manifest()
    recognizer = "mlx" if transcription_model == "mlx" else "whisperx"
    groups = model_groups(transcription_model, diarization_model)
    if not offline and "community-1" in groups and not os.getenv("HF_TOKEN", "").strip():
        gated_missing = any(i.get("group") == "community-1" and
            (not (models_dir / i["path"]).is_file() or (models_dir / i["path"]).stat().st_size != i["size"]
             or (verify and core.digest_file(models_dir / i["path"]) != i["sha256"])) for i in manifest["files"])
        if gated_missing:
            raise core.AppError("Community-1 download requires HF_TOKEN and accepted model conditions. "
                           "Use --diarization-model nemotron for token-free setup.")
    current = core.require_platform()
    for item in manifest["files"]:
        if item.get("group") and item["group"] not in groups:
            continue
        if "platform" in item and item["platform"] != current:
            continue  # another platform's native runtime
        target = models_dir / item["path"]
        valid = target.is_file() and target.stat().st_size == item["size"]
        if valid and verify:
            core.say(f"Verifying model: {item['path']}")
            valid = core.digest_file(target) == item["sha256"]
        if valid:
            continue
        if offline:
            raise core.AppError(f"Model is missing or damaged: {target}. "
                           "Run --setup without --offline.")
        core.say(f"Downloading model: {item['path']} ({item['size'] / 1024**2:.0f} MiB)")
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".download")
        try:
            headers = {"User-Agent": "scribe/1"}
            if item.get("hf_auth"):
                token = os.getenv("HF_TOKEN", "").strip()
                if not token:
                    raise core.AppError("Community-1 download requires HF_TOKEN and accepted model conditions. "
                                   "Use --diarization-model nemotron for public, token-free setup.")
                if not item["url"].startswith("https://huggingface.co/"):
                    raise core.AppError("Gated model authentication is restricted to huggingface.co.")
                headers["Authorization"] = "Bearer " + token
            request = urllib.request.Request(item["url"], headers=headers)
            h = hashlib.sha256()
            download_size = item.get("download_size", item["size"])
            download_hash = item.get("download_sha256", item["sha256"])
            if item.get("hf_auth"):
                response = urllib.request.build_opener(ModelRedirectHandler(),
                    urllib.request.HTTPSHandler(context=core.ssl_context())).open(request, timeout=90)
            else:
                response = urllib.request.urlopen(request, timeout=90, context=core.ssl_context())
            with response, partial.open("wb") as f:
                downloaded, last = 0, -1
                while block := response.read(4 * 1024 * 1024):
                    downloaded += len(block)
                    if downloaded > download_size:
                        raise core.AppError("Downloaded file size does not match the manifest.")
                    h.update(block)
                    f.write(block)
                    percent = downloaded * 100 // download_size
                    if percent // 10 != last:
                        core.say(f"  {percent}%")
                        last = percent // 10
            if partial.stat().st_size != download_size or h.hexdigest() != download_hash:
                raise core.AppError(f"SHA-256 verification failed: {item['path']}")
            if item.get("archive_member"):
                # Read one known member; never extract untrusted archive paths to disk.
                unpacked = partial.with_name(partial.name + ".unpacked")
                try:
                    with tarfile.open(partial, "r:*") as archive:
                        member = archive.getmember(item["archive_member"])
                        if not member.isfile() or member.size != item["size"]:
                            raise core.AppError("Unexpected model archive contents.")
                        # isfile() is checked above; extractfile returns None only for other member types.
                        stream = cast(IO[bytes], archive.extractfile(member))
                        with stream, unpacked.open("wb") as out:
                            while block := stream.read(4 * 1024 * 1024):
                                out.write(block)
                    if core.digest_file(unpacked) != item["sha256"]:
                        raise core.AppError("Extracted model SHA-256 verification failed.")
                    os.replace(unpacked, target)
                finally:
                    unpacked.unlink(missing_ok=True)
            else:
                os.replace(partial, target)
        except (OSError, urllib.error.URLError) as exc:
            raise core.AppError(f"Could not download {item['path']}: {exc}") from None
        finally:
            partial.unlink(missing_ok=True)
    if diarization_model == "nemotron":
        ensure_diarization_runtime(models_dir, manifest, offline)
    if recognizer == "whisperx":
        ensure_whisperx_tokenizers(models_dir, manifest, offline)
