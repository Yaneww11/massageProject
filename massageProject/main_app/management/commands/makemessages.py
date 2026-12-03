"""makemessages that only scans the project's own code.

venv/ and the collected static/media folders live inside the project root, so
stock makemessages would pull every installed package's strings into
locale/*/django.po.
"""
from django.core.management.commands import makemessages

PROJECT_IGNORE_PATTERNS = ['venv', 'static_collected', 'media']


class Command(makemessages.Command):
    def handle(self, *args, **options):
        options['ignore_patterns'] = [*options.get('ignore_patterns', []), *PROJECT_IGNORE_PATTERNS]
        return super().handle(*args, **options)
