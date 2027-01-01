# Database changes (Liquibase)

**A module's database changes live with the module**, in `<module>-<component>/db/changelog/`:
each module that owns a schema changes it there, with its own database account, and no other
module changes it. This folder at the top of the repository is only for a database that
several modules share, whose owner the root specification names; in most products it stays
empty.

Wherever they live, the same rules hold:

- Forward-only. A released changeset is never edited; a mistake is corrected by a new
  changeset.
- No change to a database outside a changelog: no script beside it, nothing by hand.
- The data model in `docs/specs/root/` is the specification of the database and the
  changelogs are its implementation. A table or column that the data model does not have
  is a defect in the change.
- State the impact in the merge request block (`db: additive | transformational | destructive`).

Changes to any `db/changelog/` folder need approval from the leads team.
