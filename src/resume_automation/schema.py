"""Compatibility import for the original Template 1 schema module."""

import sys

from resume_automation_template1 import schema

sys.modules[__name__] = schema
