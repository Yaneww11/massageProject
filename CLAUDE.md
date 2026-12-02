# CLAUDE.md

## Commands

Activate the virtualenv first: `source venv/bin/activate`. `venv/` isn't checked out in git worktrees: there, use the main repo's `venv/bin/python`.

- `python manage.py populate_db` — fills the DB with realistic sample data (specialists, services, reservations, comments).
- `python manage.py createsuperuser` — prompts for a phone number, the `USERNAME_FIELD`.
- Test labels carry the outer package: `python manage.py test massageProject.main_app.tests.reservations.test_scheduling`.
- Full suite: `python manage.py test --parallel` (about 2 minutes). CI (`.github/workflows/ci.yml`) also runs `makemigrations --check`.

## Reservation gotchas

- `Reservation.save()` calls `full_clean()`, so `clean()` (2-hour lead time, specialist working hours, overlap with active reservations) runs on every save, including in tests and scripts.
- Inside `clean()`, read FKs through their `_id` attribute (`self.service_id`); the related object may not be populated yet.
- Soft delete: `objects` excludes `status='deleted'`, `all_objects` returns everything. Delete means `change_status(STATUS_DELETED, user)`, which also stamps `status_updated_at`/`status_updated_by`. Use `change_status` for every status change.
- Users can edit/delete only their own reservations, and only more than 24 hours before the appointment.
- `HomePage` is a singleton: `HomePage.objects.first()`.

## Frontend conventions

`site_config` (the `SiteConfiguration` singleton, injected into every template) drives look, wording, and feature toggles:

- **Colors**: use the CSS variables from `templates/partials/theme_overrides.html` (`var(--primary-color)` …). A new themable color gets a `SiteConfiguration` field plus a matching variable there.
- **Terminology**: labels for services/specialists come from `site_config.service_singular`, `service_plural`, `specialist_singular`, `specialist_plural`.
- **Feature flags**: wrap booking, comments, and Google-login UI in `site_config.booking_enabled`, `comments_enabled`, `google_login_enabled`.
- **Admin help text**: every `main_app` field rendered on the frontend has a `help_text` telling the non-technical site owner, in plain language, which page/section shows it (no file paths). When a field starts rendering somewhere new, extend its `help_text` (append to existing format notes; keep them).

## Rules

- Surgical changes: every changed line traces to the request; mention unrelated dead code rather than removing it.
- After adding any user-facing static text (template strings, form labels, validation messages), update translations: `python manage.py makemessages -l bg -l en`, fill the new `msgid`s in `locale/bg/LC_MESSAGES/django.po` and `locale/en/LC_MESSAGES/django.po`, then `python manage.py compilemessages -l bg -l en`. Both commands are project overrides that skip `venv/`.
- The site owner rewrites page text through the bg catalog (a `msgstr` that differs from its Bulgarian `msgid`, or `[empty]` to hide it), so `msgstr`s are content, not translations. A test asserting a template's own wording runs under `@override_settings(LOCALE_PATHS=[])`.

## Agent skills

### Issue tracker

Issues/specs live as markdown files under `.scratch/<feature-slug>/`. See `docs/agents/issue-tracker.md`. Implementer subagents in worktrees: `docs/agents/implementer-setup.md`.

### Domain docs

Single-context layout — root `CONTEXT.md` + `docs/adr/`. See `docs/agents/domain.md`.
