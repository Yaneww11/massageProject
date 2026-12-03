"""compilemessages that only compiles the project's own catalogs.

Stock compilemessages walks every locale/ folder under the project root, which
includes the installed packages inside venv/.
"""
from django.core.management.commands import compilemessages

from .makemessages import PROJECT_IGNORE_PATTERNS


class Command(compilemessages.Command):
    def handle(self, *args, **options):
        options['ignore_patterns'] = [*options.get('ignore_patterns', []), *PROJECT_IGNORE_PATTERNS]
        return super().handle(*args, **options)
