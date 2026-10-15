"""Cheap foreground ranking, never a product identity or confidence score."""
import math

import cv2
import numpy as np

# Three exposures at 30 FPS; adjacent frames are still not corroboration.
EVIDENCE_GAP = .10


def thumbnail(image):
    height,width = image.shape[:2]
    if height % 120 == 0 and width % 160 == 0:
        small = image[::height//120,::width//160].astype(np.uint16)
        return ((small[:,:,0]*29+small[:,:,1]*150+small[:,:,2]*77) >> 8).astype(np.uint8)
    return cv2.cvtColor(cv2.resize(image, (160, 120)), cv2.COLOR_BGR2GRAY)


def foreground_mask(gray, base):
    delta = gray.astype(np.int16)-base.astype(np.int16)
    # Camera auto exposure can change the whole background between snapshots.
    # Compensate the global brightness shift before scoring local motion.
    return np.abs(delta-float(np.median(delta))) > 18


def quality_from_gray(gray, base):
    mask = foreground_mask(gray,base)
    area = float(mask.mean())
    if np.count_nonzero(mask) < 12 or area < .004:
        return (False, 0., 0., 0.)
    subject = gray[mask]
    exposure = float(((subject > 12) & (subject < 243)).mean())
    laplacian = cv2.Laplacian(gray, cv2.CV_32F)
    detail = float(np.mean(laplacian[mask] ** 2))
    # Full-image illumination shifts should not dominate a localized passage.
    locality = min(1., .35 / max(area, 1e-6))
    # Averaging only over changed pixels rewards a handful of JPEG/noise pixels
    # on the LED strip more than a visible package. Score how much usable
    # foreground detail exists, not just how sharp its sharpest few pixels are.
    return (True, exposure, math.log1p(detail) * locality * math.sqrt(min(area,.35)), min(area, .35))


def corner_fragment(box, shape):
    """Tiny detections clipped by two image edges need a better view."""
    height,width = shape[:2]
    x,y,w,h = box
    edges = sum((x <= 2, y <= 2, x+w >= width-2, y+h >= height-2))
    return edges >= 2 and w*h < width*height*.10


def foreground_quality(image, reference):
    return quality_from_gray(thumbnail(image), thumbnail(reference))
