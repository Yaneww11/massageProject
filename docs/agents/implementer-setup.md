# Implementer setup (agents working in a git worktree)

Read this when you build a ticket in a worktree under `.claude/worktrees/`.

1. **Base branch.** Worktrees can start on `main` instead of the integration branch. Check `git merge-base --is-ancestor <integration-branch> HEAD`; if it's false, run `git switch -c ticket/NN-<slug> <integration-branch>`.
2. **Interpreter.** `venv/` isn't in the worktree. Run the main repo's `venv/bin/python` and leave the worktree without a `venv` symlink.
3. **`.env`.** Claude Code copies it in through `.worktreeinclude`. A worktree made by hand with `git worktree add` lacks it, so copy it from the main repo.
4. **Tests.** Each checkout gets its own test database (`settings.py`, derived from `BASE_DIR`), so concurrent agents don't collide. Run `python manage.py test --parallel`; the suite is expected to be fully green.
5. **Translations.** `makemessages` and `compilemessages` are safe to run in a worktree; see the translations rule in `CLAUDE.md`.
6. **Migrations.** Generate with `makemigrations`. Two tickets landing in parallel can pick the same number; whoever merges second renumbers theirs and its `dependencies`.
