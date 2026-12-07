"""Compatibility import for the Template 2 office module."""

import sys

from ..template2 import office

sys.modules[__name__] = office
