"""Compatibility import for the Template 2 source readers."""

import sys

from ..template2 import sources

sys.modules[__name__] = sources
