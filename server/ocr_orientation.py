"""Bounded, page-local orientation hints and OCR confidence diagnostics."""
import numpy as np
from PIL import ImageOps


def orientation_candidates(image):
    """Prefer the axis that resembles horizontal text rows, not page shape.

    Scan metadata may describe only the sheet and leave its content sideways.
    Use transitions rather than dark-pixel counts to avoid treating table
    borders as text. This is a heuristic only; recognition must still
    support the chosen angle.
    """
    reduced = ImageOps.grayscale(image)
    reduced.thumbnail((1200, 1200))
    ink = np.asarray(reduced) < 180
    if not ink.size or ink.mean() < .001:
        return (0,)

    def row_score(pixels):
        # A long table rule has few transitions. A horizontal printed line
        # contains many alternating dark/light runs, concentrated in a narrow
        # horizontal band. Variation of run counts captures this even beside
        # tall columns or a large blank margin.
        transitions = np.count_nonzero(pixels[:, 1:] != pixels[:, :-1], axis=1)
        runs = np.maximum(0, transitions - 6)
        return float(np.std(runs) / max(1., np.mean(runs)))


    horizontal, vertical = row_score(ink), row_score(ink.T)
    if vertical > 1.3 * horizontal:
        return (-90, 90, 0)
    if horizontal > 1.3 * vertical:
        return (0, 180)
    # Neither axis is convincing. Try upside-down first; allow one sideways
    # retry only for a catastrophically low-confidence first orientation.
    return (0, 180, -90)


def recognition_quality(groups):
    weighted = [(conf, min(15, sum(c.isalnum() for c in word)))
                for words in groups.values() for word, conf in words]
    count = sum(weight for _, weight in weighted)
    if not count:
        return 0., 0., 0
    mean = sum(max(0., conf) * weight for conf, weight in weighted) / count
    high = sum(weight for conf, weight in weighted if conf >= 75) / count
    return mean, high, count


def weak_recognition(quality):
    mean, high, count = quality
    return not count or mean < 50 or high < .28


def needs_orientation_retry(quality):
    mean, high, count = quality
    return not count or mean < 65 or high < .45


def better_recognition(candidate, previous):
    mean, high, count = candidate
    old_mean, old_high, old_count = previous
    if not count:
        return False
    if not old_count:
        return True
    # Never replace a mostly legible page with a tiny recognizable fragment.
    return count >= old_count * .25 and (mean + 25 * high) > (old_mean + 25 * old_high) + 8


def needs_layout_retry(quality):
    """A standalone scan may not be a single text block (logos, side columns)."""
    mean, high, count = quality
    return bool(count and (mean < 82 or high < .78))


def better_layout_recognition(candidate, previous):
    """Require materially better confidence while retaining nearly all text.

    A sharp crop or sparse text fragment must not displace a complete scan.
    Layout selection remains an OCR heuristic, not confirmation of facts.
    """
    return candidate[2] >= previous[2] * .85 and better_recognition(candidate, previous)
