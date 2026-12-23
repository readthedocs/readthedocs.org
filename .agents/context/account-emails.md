# Account emails

Pull requests: the one that adds this file.

## What it is

Users manage their email addresses with allauth's email page (`/accounts/email/`).
Login requires a verified email (`ACCOUNT_EMAIL_VERIFICATION = "mandatory"`),
so `AccountAdapter.can_delete_email` refuses to remove a user's last verified email.

## Decisions

### Eric

- Fix the lockout on our side, in the adapter, instead of waiting for allauth.
  A support user removed their only email and could no longer log in, even with GitHub.

## Implementer's calls

- The rule is "keep one verified email", not "keep one email":
  an unverified email does not let the user log in.
- The error shown is allauth's "You cannot remove your primary email address" message.

## Known gaps

- allauth itself only blocks removing the last email when email is the only login method.
  It could also block it when verification is mandatory; nothing is reported upstream yet.
- Users already without a verified email stay locked out; staff fix those in the admin.

## Map of the code

- `readthedocs/core/adapters.py`: `AccountAdapter.can_delete_email`.
- `readthedocs/core/tests/test_adapters.py`: `AccountAdapterTest`.

## Traps

- In tests, logging in makes allauth create an `EmailAddress` from `User.email`.
  Give the user the same email as the fixture, or the user ends up with two.

## How to check

`tox -e py314 -- -k AccountAdapterTest --reuse-db --nomigrations`
