"""Prepare vertical facility names for horizontal text recognition."""
import cv2
import numpy as np


def production_title_strip(image):
    if image is None or image.shape[:2] != (720, 1280):
        return None
    panel = image[65:505, 210:300, :3]
    # Exclude the red help/intro controls below the name. Keep dark ink,
    # including its antialiased edges, without treating the paper as ink.
    ink = ((cv2.cvtColor(panel, cv2.COLOR_RGB2GRAY) < 100)
           & (np.ptp(panel.astype(np.int16), axis=2) < 70))
    rows = np.flatnonzero(ink.sum(axis=1) >= 4)
    runs = []
    for row in rows:
        if not runs or row - runs[-1][-1] > 3:
            runs.append([row])
        else:
            runs[-1].append(row)
    runs = [run for run in runs if run[-1] - run[0] >= 18]
    if not 2 <= len(runs) <= 6 or any(run[-1] - run[0] > 95 for run in runs):
        return None
    tiles = [cv2.resize(panel[max(0, run[0]-3):run[-1]+4], (90, 80),
                        interpolation=cv2.INTER_CUBIC) for run in runs]
    return np.concatenate(tiles, axis=1)
