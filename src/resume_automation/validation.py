"""Compatibility import for the original Template 1 validation module."""

import sys

from resume_automation_template1 import validation

sys.modules[__name__] = validation
