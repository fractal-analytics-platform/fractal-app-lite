import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import tarfile
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import certifi

from fractal_lite._execution import pixi_executable
from fractal_lite._tasks import (
    DirectoryTaskSource,
    GitReleaseTaskSource,
    TarballTaskSource,
    Task,
    TaskSourceInfo,
    _find_pyproject,
)

logger = logging.getLogger(__name__)


def _fractal_lite_dir() -> Path:
    """Base user data directory for fractal_lite. Defaults to ~/fractal_lite.

    Override with the FRACTAL_LITE_DIR environment variable.
    """
    return Path(os.environ.get("FRACTAL_LITE_DIR", "~/fractal_lite")).expanduser()


def _fractal_collection_dir() -> Path:
    """Where collected task packages are stored: {FRACTAL_LITE_DIR}/collected_tasks."""
    return _fractal_lite_dir() / "collected_tasks"


# Fractal manifest task types this runner can model and execute. Each entry
# maps to a concrete class in ``_tasks.py``; anything else is skipped during
# collection.
SUPPORTED_TASK_TYPES = (
    "converter_compound",
    "compound",
    "converter_non_parallel",
    "parallel",
)


def _ensure_pixi_env(package_dir: Path) -> None:
    """Best-effort: install the package's pixi env if it isn't present yet.

    Tasks run via ``pixi run --manifest-path <pyproject>``, which needs an
    installed environment. Some task packages ship a ``.pixi`` directory
    already; for those that don't, try ``pixi install``. Failures (e.g. pixi
    not installed, no pixi config) are non-fatal for collection.
    """
    pyproject = package_dir / "pyproject.toml"
    if not pyproject.is_file() or (package_dir / ".pixi").is_dir():
        return
    if "[tool.pixi" not in pyproject.read_text():
        return
    try:
        subprocess.run(
            [pixi_executable(), "install", "--manifest-path", str(pyproject)],
            check=True,
            capture_output=True,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        logger.warning("Could not install pixi env for %s: %s", package_dir, e)


def _normalize_version(raw: str | None) -> str | None:
    """Normalize a version string to its dotted-number core (``X.X.X``).

    Strips surrounding whitespace and a leading ``v``/``V`` (so ``v0.5.2`` and
    ``0.5.2`` both become ``0.5.2``). Returns ``None`` when no dotted version
    can be found.
    """
    if not raw:
        return None
    raw = raw.strip()
    match = re.fullmatch(r"[vV]?(\d+(?:\.\d+)*)", raw)
    if match is None:
        # Fall back to the first dotted-number run inside a longer string.
        match = re.search(r"(\d+(?:\.\d+)+)", raw)
    return match.group(1) if match else None


def _version_from_artifact_name(name: str) -> str | None:
    """Extract a normalized version from an sdist/tarball name.

    ``fractal_lif_converters-0.6.0.tar.gz`` -> ``0.6.0`` (the trailing
    ``-<version>`` segment). Returns ``None`` when no version segment is found.
    """
    stem = name.removesuffix(".tar.gz").removesuffix(".tgz")
    match = re.search(r"-(\d+(?:\.\d+)+[0-9A-Za-z.\-+]*)$", stem)
    return _normalize_version(match.group(1)) if match else None


def _dist_name_from_pyproject(start: Path) -> str | None:
    """Read ``[project].name`` (the distribution name) from the nearest pyproject.

    This is the package's PyPI/distribution name (e.g. ``fractal-tasks-core``),
    which matches the curated package index and Fractal's ``task.pkg_name``.
    Any failure (no pyproject, malformed, missing key) yields ``None``.
    """
    pyproject = _find_pyproject(start)
    if pyproject is None:
        return None
    try:
        meta = tomllib.loads(pyproject.read_text())
        return meta["project"]["name"]
    except (KeyError, OSError, tomllib.TOMLDecodeError):
        return None


def _version_from_pixi_env(start: Path) -> str | None:
    """Best-effort: read the installed package version from its pixi env.

    Locates the ancestor ``pyproject.toml``, reads ``[project].name``, then asks
    the package's pixi environment for the installed distribution version (which
    handles dynamic versions, e.g. hatch-vcs). Any failure (no pyproject, pixi
    not installed, package not installed) yields ``None``.
    """
    pyproject = _find_pyproject(start)
    if pyproject is None:
        return None
    dist_name = _dist_name_from_pyproject(start)
    if dist_name is None:
        return None
    try:
        result = subprocess.run(
            [
                pixi_executable(),
                "run",
                "--manifest-path",
                str(pyproject),
                "python",
                "-c",
                "import importlib.metadata as m,sys; print(m.version(sys.argv[1]))",
                dist_name,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, OSError) as e:
        logger.warning("Could not determine version from pixi env for %s: %s", start, e)
        return None
    return _normalize_version(result.stdout)


def _recompute_version(source_info: TaskSourceInfo) -> str | None:
    """Re-derive a source's version from its live origin (no re-download).

    Mirrors how :func:`collect_from_gitrelease` / :func:`collect_from_targz` /
    :func:`collect_from_dir` originally compute the version, so a stored source
    can be refreshed cheaply (e.g. on registry load) without re-collecting:

    - GitRelease: from the tag.
    - Tarball, and a Directory whose ``path`` is a ``.tar.gz``
      (tarball-collected): from the artifact filename.
    - Directory (a real local directory): from the installed pixi env.
    """
    if isinstance(source_info, GitReleaseTaskSource):
        return _normalize_version(source_info.tag)
    if isinstance(source_info, TarballTaskSource):
        return _version_from_artifact_name(source_info.path.name)
    name = source_info.path.name
    if name.endswith(".tar.gz") or name.endswith(".tgz"):
        return _version_from_artifact_name(name)
    return _version_from_pixi_env(source_info.source_location)


def find_manifest_file(
    package_dir: Path, manifest_name: str = "__FRACTAL_MANIFEST__.json"
) -> Path:
    manifest_path = list(package_dir.rglob(manifest_name))
    if len(manifest_path) == 0:
        raise FileNotFoundError(
            f"Manifest file {manifest_name} not found in the package."
        )
    elif len(manifest_path) > 1:
        raise FileExistsError(
            f"Multiple manifest files {manifest_name} found in the package."
        )
    return manifest_path[0]


def _extract_and_collect(
    tarball_path: Path, collection_dir: Path, source_info: TaskSourceInfo
) -> list[Task]:
    """Extract a ``.tar.gz`` task package into ``collection_dir`` and collect it.

    The package directory is the tarball's name with the ``.tar.gz`` suffix
    removed; ``source_info`` is forwarded to :func:`collect_from_dir` (whose
    ``source_location`` is then refined to the manifest's parent directory).
    """
    with tarfile.open(tarball_path, "r:gz") as tar:
        tar.extractall(path=collection_dir)
    package_dir = (
        collection_dir / tarball_path.name.removesuffix(".tar.gz")
    ).absolute()
    source_info = source_info.model_copy(update={"source_location": package_dir})
    return collect_from_dir(package_dir, collection_dir, source_info=source_info)


def collect_from_targz(task_path: Path, collection_dir: Path) -> list[Task]:
    task_info = DirectoryTaskSource(
        path=task_path.absolute(),
        source_location=collection_dir,
        package_id=task_path.name,
        version=_version_from_artifact_name(task_path.name),
    )
    return _extract_and_collect(task_path, collection_dir, source_info=task_info)


def collect_from_dir(
    task_path: Path, collection_dir: Path, source_info: TaskSourceInfo | None = None
) -> list[Task]:
    manifest_path = find_manifest_file(task_path)
    with open(manifest_path) as f:
        manifest = json.load(f)
    assert manifest["manifest_version"] == "2"
    # Executable paths in the manifest are relative to the manifest's directory.
    # The manifest's parent is the one place the extracted package dir is known
    # for every collection path, so resolve the distribution ``pkg_name`` here.
    pkg_name = _dist_name_from_pyproject(manifest_path.parent)
    if source_info is None:
        source_info = DirectoryTaskSource(
            path=task_path.absolute(),
            source_location=manifest_path.parent,
            package_id=f"local:{task_path.stem}",
            pkg_name=pkg_name,
            version=_version_from_pixi_env(manifest_path.parent),
        )
    else:
        source_info = source_info.model_copy(
            update={"source_location": manifest_path.parent, "pkg_name": pkg_name}
        )
    tasks = []
    for raw_task in manifest["task_list"]:
        if raw_task["type"] in SUPPORTED_TASK_TYPES:
            try:
                task = Task(task=raw_task, source_info=source_info)
                tasks.append(task)
            except Exception as e:
                logger.error(
                    "Error parsing task %r (executable %r): %s",
                    raw_task.get("name", "unknown"),
                    raw_task.get("executable_non_parallel", "unknown"),
                    e,
                )
                continue
        else:
            # Manifest task whose Fractal type the runner cannot execute yet.
            # See SUPPORTED_TASK_TYPES above for the full list of supported types.
            # Warn rather than drop silently so the gap is visible at collection time.
            logger.warning(
                "Skipping task %r: task type %r is not supported "
                "(see SUPPORTED_TASK_TYPES).",
                raw_task.get("name", "unknown"),
                raw_task["type"],
            )
    return tasks


def _parse_github_repo(repo_url: str) -> tuple[str, str]:
    """Extract ``(owner, repo)`` from a GitHub repository URL.

    Tolerates a trailing slash, a ``.git`` suffix, and full asset/release URLs
    (e.g. ``.../owner/repo/releases/download/...``) by taking the first two path
    segments.
    """
    parts = urlsplit(repo_url)
    if parts.netloc not in ("github.com", "www.github.com"):
        raise ValueError(f"Not a GitHub repository URL: {repo_url!r}")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) < 2:
        raise ValueError(f"Could not parse owner/repo from URL: {repo_url!r}")
    owner, repo = segments[0], segments[1]
    return owner, repo.removesuffix(".git")


def _ssl_context() -> ssl.SSLContext:
    """SSL context trusting certifi's CA bundle.

    The PyInstaller-frozen backend can't locate the system CA store (notably on
    macOS), so HTTPS requests would fail with ``CERTIFICATE_VERIFY_FAILED``.
    """
    return ssl.create_default_context(cafile=certifi.where())


def _resolve_release_asset(
    owner: str, repo: str, tag: str | None
) -> tuple[str, str, str]:
    """Resolve a GitHub release's ``.tar.gz`` asset via the REST API.

    Queries the release for ``tag`` (or the latest release when ``tag`` is
    ``None``) and returns ``(download_url, asset_name, resolved_tag)`` for the
    first asset whose name ends in ``.tar.gz``.

    Raises:
        ValueError: If the repository or the release for ``tag`` does not exist.
        RuntimeError: If the release has no ``.tar.gz`` asset.
    """
    if tag is None:
        api_url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    else:
        api_url = f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
    req = urllib.request.Request(
        api_url, headers={"Accept": "application/vnd.github+json"}
    )
    try:
        # trusted GitHub API URL
        with urllib.request.urlopen(req, context=_ssl_context()) as resp:
            release = json.load(resp)
    except urllib.error.HTTPError as err:
        if err.code != 404:
            raise
        if tag is None:
            raise ValueError(
                f"No releases found for {owner}/{repo} (or the repository does "
                "not exist)."
            ) from err
        raise ValueError(
            f"No GitHub release tagged {tag!r} in {owner}/{repo}. Check the "
            f"available releases at https://github.com/{owner}/{repo}/releases, "
            "or leave the tag blank to use the latest one."
        ) from err
    resolved_tag = release["tag_name"]
    for asset in release.get("assets", []):
        if asset["name"].endswith(".tar.gz"):
            return asset["browser_download_url"], asset["name"], resolved_tag
    raise RuntimeError(
        f"No .tar.gz asset found in release {resolved_tag!r} of {owner}/{repo}."
    )


def collect_from_gitrelease(
    repo_url: str, tag: str | None, collection_dir: Path
) -> list[Task]:
    """Download a GitHub release tarball and collect the tasks it contains.

    The release's ``.tar.gz`` asset is resolved via the GitHub API (``tag=None``
    means the latest release), downloaded into ``collection_dir``, extracted, and
    collected. The resulting tasks carry a :class:`GitReleaseTaskSource` recording
    the concrete resolved tag, so they can be re-downloaded on recollection.
    """
    owner, repo = _parse_github_repo(repo_url)
    asset_url, asset_name, resolved_tag = _resolve_release_asset(owner, repo, tag)
    collection_dir.mkdir(parents=True, exist_ok=True)
    download_path = collection_dir / asset_name
    # trusted GitHub asset URL
    with (
        urllib.request.urlopen(asset_url, context=_ssl_context()) as resp,
        open(download_path, "wb") as f,
    ):
        shutil.copyfileobj(resp, f)
    source_info = GitReleaseTaskSource(
        repo_url=repo_url,
        tag=resolved_tag,
        source_location=collection_dir,
        package_id=f"{repo}@{resolved_tag}",
        version=_normalize_version(resolved_tag),
    )
    return _extract_and_collect(download_path, collection_dir, source_info=source_info)


def collect_from_source_info(
    source_info: TaskSourceInfo, collection_dir: Path
) -> list[Task]:
    if isinstance(source_info, DirectoryTaskSource):
        # Forward the stored source so re-collection preserves the package's
        # identity (``package_id``/``unique_id``). Tarball packages are stored as a
        # ``DirectoryTaskSource`` pointing at their extracted dir, so without this
        # they would be re-collected under a fresh ``local:`` id — changing their
        # unique_id and breaking kwargs preservation and workflow re-resolution.
        return collect_from_dir(
            source_info.source_location, collection_dir, source_info=source_info
        )
    elif isinstance(source_info, TarballTaskSource):
        return collect_from_targz(source_info.source_location, collection_dir)
    elif isinstance(source_info, GitReleaseTaskSource):
        return collect_from_gitrelease(
            source_info.repo_url, source_info.tag, collection_dir
        )
    else:
        raise ValueError(f"Unknown TaskSourceInfo type: {source_info}")
