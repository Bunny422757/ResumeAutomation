"""Compatibility import for the original Template 1 overviews module."""

import sys

from resume_automation_template1 import overviews

sys.modules[__name__] = overviews
