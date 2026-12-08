# Accounts and access control

## Users and logging in

* `accounts.User` extends Django's `AbstractUser`. Email is optional but
  unique (case-insensitively) when given; a database constraint enforces it.
* Users log in with their username **or** email address
  (`accounts.backends.UsernameOrEmailBackend`). Usernames can't contain `@`
  (`accounts.forms`); input with `@` is tried as an email address first, then
  as a username (older accounts may have `@` in it). Adding a member on the
  Members page looks people up the same way, and nobody can change their own
  role there.
* Passwords use Django's default hashing and validators.
* Logout is POST only. CSRF protection is on everywhere.
* A login session lasts two weeks (`SESSION_COOKIE_AGE`).

## Limits on failed attempts (`accounts/throttle.py`)

Password and access code guessing is limited with the `throttled` view
decorator, applied to the login page, the admin login and access code
redemption (`/code/`, typed or from a link). Failed attempts are counted in
fixed 15-minute windows:

| Counted per | Limit | Applies to |
|---|---|---|
| Account name (as typed, case-insensitive) | 10 failures | login, admin login |
| Client address | 50 failures | login, admin login, access codes |

Over a limit, further attempts are refused with HTTP 429 ("Too many
attempts") until the window ends, without checking the password or code.
A successful login clears the account name's count; the address count stays
until its window ends. Names and addresses are stored only as hashes in the
cache keys.

Behind a reverse proxy (`KIPINA_BEHIND_PROXY=true`) the client address is
the last `X-Forwarded-For` entry, the one the proxy added. The counts live
in the cache: with the default `locmem://` every worker process counts on
its own, so production should use `KIPINA_CACHE_URL=db://` or Redis
(deployment.md).

## Sign-up modes (`KIPINA_SIGNUP_MODE`)

| Mode | Default for | Who can make an account | Who can create competitions |
|---|---|---|---|
| `open` | development, laptop mode (`scripts/start.sh`) | Anyone who reaches the server (Sign up page, no email confirmation) | Every user |
| `invite` | production / container | Only someone holding an invitation link | Users with the `competitions.add_competition` permission (given by a site invitation with "may create competitions", or in the admin) |

## Invitations

Invitations (`accounts.Invitation`) are created by

* **site staff** at *Administration → Maintenance → Invite users*, optionally
  allowing the invitee to create competitions, or
* **competition owners and organisers** on the competition's *Members* page,
  by typing an email address that has no account yet. The invitation then
  also grants a role in that competition.

The invitation link contains a random token; only its SHA-256 hash is stored.
When email is configured, the link is emailed. It is **always shown once to
the inviter** as well, so invitations work without an email server (e.g. on
a LAN or before SMTP is set up).

A link is valid for `KIPINA_INVITATION_MAX_AGE_DAYS` (14) days, works once
and can be revoked. Opening it either creates a new account (the email
address comes from the invitation) or, for a logged-in user, adds the granted
role to the current account. An invitation never lowers an existing role.

## Password reset

With email configured, Django's standard reset flow is used (links valid one
day). Without email, the reset page tells the user to ask an administrator,
who can set a password in the admin or with `manage.py changepassword`.

## Roles in a competition

| Permission | Owner | Organiser | Judge | Viewer | Anonymous |
|---|:-:|:-:|:-:|:-:|:-:|
| View results (`view_results`) | ✓ | ✓ | ✓ | ✓ | if results are public |
| Enter results (`enter_results`) | ✓ | ✓ | ✓ | | |
| Edit series, patrols, tasks; jury, backup download; tie-breaks and patrol lists on the competition definition page (`edit_setup`) | ✓ | ✓ | | | |
| Members, invitations, access codes (`manage_access`) | ✓ | ✓ (judges and viewers only) | | | |
| Basic information and data entry mode on the competition definition page, delete, replace from a backup (`manage_competition`) | ✓ | | | | |

* The competition definition page (`/c/<slug>/settings/`) needs `edit_setup`
  and shows only the sections the visitor may save; posting another section
  is refused (403). Every role with `manage_competition` also has
  `edit_setup`.
* The creator of a competition becomes its owner.
* Superusers are treated as owners of every competition.
* Nobody can change their own role or remove themselves through the members
  page (use *Leave competition*). The last owner cannot leave.

## Judges limited to tasks

A judge *membership* can be limited to chosen tasks, like an access code
(`Membership.tasks`, set with `Membership.set_tasks()`). Owners and organisers
choose the tasks when adding a judge or later on the members page
(*Limit tasks*). A limited judge sees and may enter only those tasks; viewing
results is not limited. Entering `kesk` is the exception by design: a patrol
that drops out does not continue, so a limited judge's `kesk` marks the patrol
dropped out from that task on, in later tasks too.

* Only judges are limited. Changing the role to anything else removes the
  limit, and owners, organisers and superusers are never limited.
* The limit is a flag (`tasks_limited`) next to the task list, as for access
  codes. If all of a judge's tasks are deleted the judge may enter
  **nothing**, instead of silently gaining every task.
* An invitation can carry the same limit (`Invitation.tasks`). Accepting it
  never narrows an existing membership: an unlimited invitation lifts a
  judge's limit, a limited one adds its tasks, and a limited invitation does
  not limit an unlimited judge.
* Replacing a competition from a backup relinks the limit to the tasks with
  the same series and task name; tasks that are not found drop out (with a
  warning) and the judge stays limited.
* A visitor may enter a task if their membership **or** any redeemed code
  allows it, so a limited judge who redeems an unlimited judge code may enter
  every task.

## Access codes

For checkpoint judges who should not need an account. An owner or organiser
creates a code with a label (e.g. "Checkpoint 3"), a role (judge or viewer)
and an optional expiry. The code (`ABCD-EFGH-JKMN`, 12 characters from an
alphabet without look-alike characters, ~59 bits) and a link containing it
are shown once; only the hash is stored.

A judge code can be **limited to chosen tasks** (e.g. one checkpoint's
task); with none chosen it allows entry for all tasks. Whether a code is
limited is stored as a flag (`AccessCode.tasks_limited`), so a limited code
whose tasks are all deleted allows entry for nothing. A code limited to one
task opens that task's entry grid directly when redeemed, which makes a
printed QR code at the checkpoint a one-step login. Members' rights are never
limited by codes they redeem (a member is limited only by their own
membership, see above).

Redeeming a code stores the code's id in the browser session. Every request
re-checks that the code is still valid, so **revoking a code takes effect
immediately** on all devices. "Last used" is updated at most every five
minutes.

Every saved result records who saved it: the user, or the access code
(`InputValue.entered_by` / `entered_with_code`).

## How permissions are checked

Everything goes through `competitions.access.get_access(request, competition)`,
which returns an `Access` object with the visitor's strongest role from
membership, superuser status, redeemed access codes and public results.
Views use the `@competition_view(Perm.X)` decorator, which loads the
competition from the URL, requires the permission (anonymous visitors are
sent to the login page, others get 403), and passes `access` to the view.

When adding a feature, add a `Perm` if none fits, map it to roles in
`ROLE_PERMISSIONS`, and test it in `competitions/tests/test_access.py`.

## Planned

* SSO and two-factor authentication via django-allauth, when needed.
