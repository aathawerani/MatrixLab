# Support pack

What support staff, and in time a support assistant, need in order to help someone with this
product: which services exist, where their logs are, what to collect for each kind of problem,
and what is already known.

**Everything in this folder is published.** When a version is released, the pipeline copies
this folder to the documents system (`Products/<product>/v<line>/<version>/Support/`), where
support reads it. Nothing else in the repository is copied. So:

- Write for someone outside the development team.
- No secrets, no internal host names or addresses, no customer names, no source code.
- Change it in the same merge request as the code it describes. A new service or a new log
  file is not finished until it is listed here.

Changes need a lead's approval (`.gitlab/protected-paths.yml`).
