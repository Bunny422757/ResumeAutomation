"""Compatibility import for the original Template 1 extraction module."""

import sys

from resume_automation_template1 import extraction

sys.modules[__name__] = extraction
