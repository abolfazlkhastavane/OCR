"""Replacement for the one pyclipper use: growing a rotated text box."""
import cv2
import numpy as np

JT_ROUND = ET_CLOSEDPOLYGON = 0


class PyclipperOffset:
    def AddPath(self, path, *_):
        self.path = np.array(path, np.float32)

    def Execute(self, d):
        c, (w, h), angle = cv2.minAreaRect(self.path)
        return [cv2.boxPoints((c, (w + 2 * d, h + 2 * d), angle)).round().astype(int).tolist()]
