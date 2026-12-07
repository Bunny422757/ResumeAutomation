"""Compatibility import for the original Template 1 coverage module."""

import sys

from resume_automation_template1 import coverage

sys.modules[__name__] = coverage
