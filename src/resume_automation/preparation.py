"""Compatibility import for the relocated Template 2 preparation module."""

import sys

from .template2 import preparation

sys.modules[__name__] = preparation
