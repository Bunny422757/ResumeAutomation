"""Compatibility import for the original Template 1 presentation module."""

import sys

from resume_automation_template1 import presentation

sys.modules[__name__] = presentation
