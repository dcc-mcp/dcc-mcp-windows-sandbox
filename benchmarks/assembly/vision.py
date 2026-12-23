"""Read the actual palette in the latest authorized client image. Never replay a click."""

import base64
import io
from PIL import Image


def decode(encoded):
    if not encoded:
        raise ValueError("No captured window in DCC-CUA result")
    return Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))).convert(
        "RGB"
    )


def color(pixel):
    r, g, b = pixel
    if r < 77 and g > 133 and b > 176 and b > g + 16:
        return "ready"
    if r < 98 and g > 172 and g > b + 39:
        return "done"
    return None


def locate(im, count):
    # The expected tile pitch belongs to the reviewed palette, independent of X11 decorations.
    # Search for the first 9x10 marker on either side of its expected origin.
    pix = im.load()
    first = None
    for y in range(227, 300):
        for x in range(69, 112):
            state = color(pix[x, y])
            if state and all(
                color(pix[x + i, y + j]) == state for i, j in ((7, 0), (0, 8), (7, 8))
            ):
                first = (x + 4, y + 4)
                break
        if first:
            break
    if not first:
        raise ValueError("No visible modeling controls")
    return [(first[0] + 128 * (i % 2), first[1] + 25 * (i // 2)) for i in range(count)]


def progress(im, points):
    pix = im.load()
    n = 0
    for index, (x, y) in enumerate(points):
        samples = [color(pix[x + dx, y + dy]) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
        if samples.count("done") >= 7:
            if index != n:
                raise ValueError("Out-of-order part completion")
            n += 1
        elif samples.count("ready") < 7:
            raise ValueError(f"Hidden or ambiguous control {index}")
    return n


class FeedbackClock:
    """Bound screenshot demand by the recent time to visible feedback, never by tool ACKs."""

    def __init__(self):
        self.delay_ms = 80

    def observed(self, visible_ms):
        # Keep a slow save or a single stalled frame from governing the next action.
        target = min(240, max(30, visible_ms * 0.55))
        self.delay_ms = round(0.35 * self.delay_ms + 0.65 * target)

    def poll_interval(self, reads):
        return min(0.065, 0.015 * reads)
