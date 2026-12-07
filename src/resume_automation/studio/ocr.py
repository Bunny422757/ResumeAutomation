"""Compatibility import for the Template 2 ocr module."""

import sys

from ..template2 import ocr

sys.modules[__name__] = ocr
