"""Native image operations, imported only inside the optional OCR worker."""

import base64
import re

from volleycuts.vision.models import Profile, VisionError


def analyze(rgb, profile: Profile, api, *, preview=False):
    import cv2
    import numpy as np

    height, width = rgb.shape[:2]
    results = []
    for region in profile.regions:
        left, top = int(region.x * width), int(region.y * height)
        right, bottom = (
            int((region.x + region.width) * width),
            int((region.y + region.height) * height),
        )
        crop = rgb[top:bottom, left:right]
        if min(crop.shape[:2]) < 4:
            raise VisionError("region_too_small")
        settings = region.preprocess
        image = crop.copy()
        mask = None
        if settings.hsv_lower is not None:
            mask = cv2.inRange(
                cv2.cvtColor(crop, cv2.COLOR_RGB2HSV),
                np.array(settings.hsv_lower),
                np.array(settings.hsv_upper),
            )
            image = cv2.bitwise_and(image, image, mask=mask)
        if settings.grayscale:
            image = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        image = cv2.convertScaleAbs(image, alpha=settings.contrast)
        factor = min(settings.scale, 1024 / image.shape[1], 512 / image.shape[0])
        image = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
        if settings.denoise:
            image = cv2.medianBlur(image, 3)
        if settings.threshold != "none":
            if image.ndim == 3:
                image = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
            if settings.threshold == "adaptive":
                image = cv2.adaptiveThreshold(
                    image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
                )
            else:
                kind = cv2.THRESH_BINARY | (cv2.THRESH_OTSU if settings.threshold == "otsu" else 0)
                _, image = cv2.threshold(image, settings.threshold_value, 255, kind)
        if settings.invert:
            image = cv2.bitwise_not(image)
        item = {
            "id": region.id,
            "role": region.role,
            "accepted": False,
            "value": None,
            "confidence": 0.0,
        }
        if region.detector == "color_marker":
            fraction = float(np.count_nonzero(mask) / mask.size)
            item.update(
                present=fraction >= region.marker_fraction,
                confidence=fraction,
                accepted=True,
                coverage=fraction,
            )
        else:
            if image.ndim == 3:
                image = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
            # A quiet border improves line segmentation without fabricating digits.
            ocr_image = cv2.copyMakeBorder(image, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
            ocr_image = np.ascontiguousarray(ocr_image)
            api.ClearAdaptiveClassifier()
            api.SetImageBytes(
                ocr_image.tobytes(), ocr_image.shape[1], ocr_image.shape[0], 1, ocr_image.shape[1]
            )
            text = api.GetUTF8Text().strip()
            confidence = max(0, min(100, api.MeanTextConf())) / 100
            # Free OCR text is never returned, persisted, or logged.
            if re.fullmatch(r"[0-9]{1,3}", text):
                value = int(text)
                item.update(
                    value=value,
                    confidence=confidence,
                    accepted=region.minimum <= value <= region.maximum
                    and confidence >= profile.minimum_confidence,
                )
        if preview:

            def png(value, is_rgb=False):
                if is_rgb:
                    value = cv2.cvtColor(value, cv2.COLOR_RGB2BGR)
                ok, encoded = cv2.imencode(".png", value)
                if not ok or len(encoded) > 350000:
                    raise VisionError("preview_too_large")
                return "data:image/png;base64," + base64.b64encode(encoded).decode("ascii")

            # Bound preview crops independently of configured source resolution.
            original = crop
            if max(original.shape[:2]) > 512:
                ratio = 512 / max(original.shape[:2])
                original = cv2.resize(original, None, fx=ratio, fy=ratio)
            item.update(original=png(original, True), processed=png(image, image.ndim == 3))
        results.append(item)
    return results
