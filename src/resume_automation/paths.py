"""Compatibility import for the original Template 1 paths module."""

import sys

from resume_automation_template1 import paths

sys.modules[__name__] = paths
