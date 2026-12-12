# Test mail role (labs only)

Runs GreenMail, a mail server made for testing: it accepts mail for any address, keeps a
mailbox per address, checks no password and delivers nothing to the outside world. SMTP is on
port 3025 and IMAP on 3143.

It exists so that a lab can prove the support desk's email end to end: a customer writes to
the support address, Zammad fetches it and opens a ticket, and the answer arrives in the
customer's mailbox. `zammad/simulate.py` plays the customer.

The role refuses to run unless the topology says `app_settings.testmail.lab_only: true`.
Never place it in a real environment: there, the support desk is pointed at a real mailbox
instead (see `zammad/README.md`).
