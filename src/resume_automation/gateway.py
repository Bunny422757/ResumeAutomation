"""Compatibility import for the relocated Template 2 gateway module."""

import sys

from .template2 import gateway

sys.modules[__name__] = gateway
