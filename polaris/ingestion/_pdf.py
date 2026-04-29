import subprocess
from pathlib import Path

_PDFTOTEXT_TIMEOUT_SEC = 15
PDF_IMAGE_CHARS_PER_PAGE_THRESHOLD = 20


def extract_pdf_text(path: Path) -> tuple[str, int]:
    """Run `pdftotext` against `path` and return `(text, num_pages)`.

    Pages are inferred from form-feed (`\\f`) markers emitted by pdftotext between
    pages: `pages = text.count("\\f") + 1` (when text is non-empty), else `1`.
    """
    try:
        result = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True,
            check=True,
            timeout=_PDFTOTEXT_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"pdftotext not available or failed: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"pdftotext not available or failed: timeout after {_PDFTOTEXT_TIMEOUT_SEC}s"
        ) from exc
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode(errors="replace") if exc.stderr else ""
        raise RuntimeError(f"pdftotext not available or failed: {stderr}") from exc

    text = result.stdout.decode(errors="replace")
    pages = text.count("\f") + 1 if text else 1
    return text, pages


def is_pdf_image(
    path: Path, *, threshold_chars_per_page: int = PDF_IMAGE_CHARS_PER_PAGE_THRESHOLD
) -> tuple[bool, float, int]:
    """Return `(is_image, chars_per_page, pages)`.

    A PDF is considered image/scan-only when its average chars-per-page is below
    `threshold_chars_per_page`. Defensive: 0 pages also counts as image.
    """
    text, pages = extract_pdf_text(path)
    if pages <= 0:
        return True, 0.0, 0
    chars = len(text.strip())
    cpp = chars / max(1, pages)
    return cpp < threshold_chars_per_page, cpp, pages
