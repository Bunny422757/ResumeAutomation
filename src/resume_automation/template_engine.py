"""Compatibility import for the original Template 1 template_engine module."""

import sys

from resume_automation_template1 import template_engine

sys.modules[__name__] = template_engine
