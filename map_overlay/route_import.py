from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtGui import QImage

from .geometry import transform_points
from .project import INK_FORMAT


def clear_pixels(ink, indices):
    # INK_FORMAT is premultiplied ARGB32, so clear all four channels together.
    np.frombuffer(ink.bits(), np.uint32)[indices] = 0


def warp_route(source, matrix, size):
    if source.shape[2] == 3:
        return cv2.warpAffine(source, matrix, size), None

    # Interpolate premultiplied colours to keep hidden RGB out of soft edges.
    # Restore straight BGR for differencing. Work one channel at a time on large maps.
    alpha = cv2.extractChannel(source, 3)
    weight = cv2.warpAffine(alpha.astype(np.float32), matrix, size)
    colors = np.empty((size[1], size[0], 3), np.uint8)
    for channel in range(3):
        weighted = cv2.multiply(cv2.extractChannel(source, channel), alpha, dtype=cv2.CV_32F)
        aligned = cv2.warpAffine(weighted, matrix, size)
        cv2.insertChannel(cv2.divide(aligned, weight, dtype=cv2.CV_8U), colors, channel)
    return colors, cv2.convertScaleAbs(weight)


class RouteExtraction:
    """Aligned source colours and a reusable difference map in reference pixels."""

    def __init__(self, reference, source, matrix, clip=None):
        h, w = source.shape[:2]
        rh, rw = reference.shape[:2]
        outline = [(0, 0), (w, 0), (0, h), (w, h)] if clip is None else clip
        corners = transform_points(outline, matrix)
        x, y = np.maximum(np.floor(corners.min(axis=0)).astype(int), 0)
        right, bottom = np.minimum(np.ceil(corners.max(axis=0)).astype(int) + 1, [rw, rh])
        if right <= x or bottom <= y:
            raise ValueError("所选地图与当前区块没有重叠。")
        self.origin = int(x), int(y)
        self.background = reference[y:bottom, x:right]
        size = int(right-x), int(bottom-y)
        local = matrix.copy()
        local[:, 2] -= self.origin
        self.colors, self.alpha = warp_route(source, local, size)
        if clip is None:
            source_mask = np.full((h, w), 255, np.uint8)
        else:
            source_mask = np.zeros((h, w), np.uint8)
            cv2.fillConvexPoly(source_mask, np.rint(clip * 16).astype(np.int32), 255, shift=4)
        outside = cv2.warpAffine(source_mask, local, size) < 255
        if self.alpha is not None:
            self.alpha[outside] = 0
            outside = self.alpha == 0
        self.score = self.difference()
        self.score[outside] = 0

    def difference(self):
        # Estimate slowly varying brightness changes on a coarse grid. A bounded
        # correction and median filter keep narrow annotations out of the estimate.
        h, w = self.colors.shape[:2]
        grid = max(1, w // 12), max(1, h // 12)
        def brightness(image):
            if self.alpha is not None:
                # Holes must not shift the local brightness estimate of nearby terrain.
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                visible = cv2.multiply(gray, self.alpha, scale=1/255)
                return cv2.resize(visible, grid, interpolation=cv2.INTER_AREA).astype(np.int16)
            small = cv2.resize(image, grid, interpolation=cv2.INTER_AREA)
            return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.int16)

        bias = np.clip(brightness(self.colors) - brightness(self.background), -48, 48)
        bias = cv2.medianBlur((bias + 128).astype(np.uint8), 7)
        bias = cv2.resize(bias, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.int16) - 128
        score = np.zeros((h, w), np.uint8)
        for channel in range(3):
            expected = self.background[:, :, channel].astype(np.int16) + bias
            # A one-pixel neighbourhood tolerates resampling along terrain edges.
            expected = np.uint8(np.clip(expected, 0, 255))
            source = self.colors[:, :, channel]
            excess = cv2.subtract(source, cv2.dilate(expected, None))
            deficit = cv2.subtract(cv2.erode(expected, None), source)
            np.maximum(score, cv2.max(excess, deficit), out=score)
        return score

    @staticmethod
    def threshold(sensitivity):
        return round(100 - .96 * sensitivity)

    def dark_frame(self, visible):
        """Find narrow black screenshot borders, leaving large dark fills alone."""
        frame = np.zeros_like(visible)
        for colors, mask, border in [(self.colors, visible, frame),
                                     (self.colors.transpose(1, 0, 2), visible.T, frame.T)]:
            if mask.shape[1] < 64 or mask.shape[0] < 12:
                continue
            for edge in (slice(0, 6), slice(-1, -7, -1)):
                dark = (colors[edge].max(axis=2) < 40) & (mask[edge] != 0)
                rows = dark.mean(axis=1) >= .9
                if not rows[-1]:
                    border[edge][rows] = dark[rows]
        return frame

    def cleanup_pixels(self, ink, sensitivity):
        """Return the weakest remaining group of isolated fragments in this draft."""
        pixels = np.frombuffer(ink.constBits(), np.uint32).reshape(self.score.shape)
        visible = (pixels != 0).astype(np.uint8)
        if not visible.any():
            return np.empty(0, dtype=np.intp)
        removal = self.dark_frame(visible)
        visible[removal != 0] = 0
        _, labels, stats, _ = cv2.connectedComponentsWithStats(visible, connectivity=8)
        area = stats[:, cv2.CC_STAT_AREA]
        width, height = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]
        span = np.maximum(width, height)
        # Preserve thin strokes even if a low-contrast line has become disconnected.
        thin = (span >= 7) & ((area <= 2 * span) | (span >= 4 * np.minimum(width, height)))
        eligible = ~thin
        eligible[0] = False
        # Bright rims and saturated annotations often include tiny detached tips.
        bright = cv2.inRange(self.colors, (222, 222, 222), (255, 255, 255))
        vivid = cv2.inRange(cv2.cvtColor(self.colors, cv2.COLOR_BGR2HSV), (0, 145, 150), (179, 255, 255))
        nearby = cv2.dilate((bright | vivid) & visible, None, iterations=5)
        eligible[labels[nearby != 0]] = False

        # Pick one non-empty tier per click. A manual cut can create new small
        # fragments at any time, so always inspect the current components again.
        threshold = self.threshold(sensitivity)
        for max_area, margin in ((40, 38), (128, 54), (256, 72)):
            remove = eligible & (area <= max_area)
            remove[labels[self.score > min(112, threshold + margin)]] = False
            if remove.any():
                removal[remove[labels]] = 1
                break
        return np.flatnonzero(removal)

    def image(self, sensitivity, clean=False):
        threshold = self.threshold(sensitivity)
        # Smooth the cut-off over eight intensity levels to avoid jagged edges.
        lut = np.clip((np.arange(256) - threshold) * 32, 0, 255).astype(np.uint8)
        alpha = cv2.LUT(self.score, lut)
        if self.alpha is not None:
            alpha = cv2.multiply(alpha, self.alpha, scale=1/255)
        rgba = cv2.cvtColor(self.colors, cv2.COLOR_BGR2RGBA)
        rgba[:, :, 3] = alpha
        h, w = alpha.shape
        ink = QImage(rgba.data, w, h, rgba.strides[0], QImage.Format.Format_RGBA8888).convertToFormat(INK_FORMAT)
        if clean:
            clear_pixels(ink, self.cleanup_pixels(ink, sensitivity))
        return ink
