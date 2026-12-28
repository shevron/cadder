"""Images as arrays: an RGBA (or RGB) array of 8-bit rows from the top, its content, and as a PNG."""

import io

import numpy as np

#: Of the larger side of the content: what a cropped picture keeps round it
MARGIN = 0.025
#: Alpha above which a pixel is part of the content
VISIBLE = 4

#: (left, top, right, bottom), in pixels
type Box = tuple[int, int, int, int]


def content_box(pixels: np.ndarray) -> Box | None:
    """The box round the RGBA image's visible pixels, ``None`` if there are none."""
    seen = pixels[:, :, 3] > VISIBLE
    rows, columns = np.flatnonzero(seen.any(axis=1)), np.flatnonzero(seen.any(axis=0))
    if not len(rows):
        return None
    return int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1


def with_margin(box: Box, size: tuple[int, int], margin: float = MARGIN) -> Box:
    """``box`` and a ``margin`` (of its larger side) round it, as far as an image of ``size`` reaches."""
    left, top, right, bottom = box
    pad = int(margin * max(right - left, bottom - top))
    return max(left - pad, 0), max(top - pad, 0), min(right + pad, size[0]), min(bottom + pad, size[1])


def cropped(pixels: np.ndarray) -> np.ndarray:
    """The RGBA image cut down to its visible pixels and a margin; an empty one stays as it is."""
    box = content_box(pixels)
    if box is None:
        return pixels
    left, top, right, bottom = with_margin(box, (pixels.shape[1], pixels.shape[0]))
    return pixels[top:bottom, left:right]


def on_background(pixels: np.ndarray, color: tuple[float, float, float]) -> np.ndarray:
    """The RGBA image over a background of ``color`` (0 to 1), as RGB."""
    alpha = pixels[..., 3:].astype(np.float32) / 255
    mixed: np.ndarray = pixels[..., :3] * alpha + np.asarray(color, dtype=np.float32) * 255 * (1 - alpha)
    return np.asarray(mixed.round(), dtype=np.uint8)


def png_bytes(pixels: np.ndarray) -> bytes:
    """The RGBA or RGB ``pixels`` as a PNG file's content."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk

    height, width, channels = pixels.shape
    data = vtk.vtkImageData()
    data.SetDimensions(width, height, 1)
    scalars = numpy_to_vtk(np.ascontiguousarray(pixels[::-1]).reshape(-1, channels), deep=True)
    data.GetPointData().SetScalars(scalars)
    writer = vtk.vtkPNGWriter()
    writer.SetInputData(data)
    writer.SetWriteToMemory(True)
    writer.Write()
    with io.BytesIO() as out:
        out.write(memoryview(writer.GetResult()))
        return out.getvalue()
