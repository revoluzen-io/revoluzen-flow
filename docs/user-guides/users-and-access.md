# Your account

The free edition of Flow has one account. This page covers how to create it, keep it
safe and use it from scripts.

If several people need to work in the same Flow, look at
[Enterprise](#working-as-a-team).

## Create the account

The first time you open Flow, it asks for a name, an email address and a password.
There is no default password. After that, sign-up is closed: nobody else can create an
account on your install, and you cannot invite other people.

If someone else wants to use the free edition, they can install their own copy. You
can share pipelines as files. See
[Export and import](pipelines.md#11-exporting-and-importing).

## Choose a good password

Flow checks the password when you create or change it. It must be long enough, must not
contain your name or email address, and must not be a common word. The screen shows
what is missing as you type.

Flow keeps only a bcrypt hash of the password, so nobody can read it back.

## Keep it safe

- By default, Flow can be opened only from the computer it runs on. Before you open it
  to a network, read [Security for a server](../security-deployment.md).
- Your saved passwords and keys are encrypted with a key file. Keep a copy of that
  file somewhere safe. Without it they cannot be read. See
  [Connections](connections.md#how-passwords-are-stored).
- Sign out when you use a shared computer.

## Use Flow from another program

Do not use your own password in scripts. Create an endpoint and an API key on the
**Triggers** page instead. A key can be limited to some IP addresses, can have an end
date, and can be removed without changing your password. See
[Start a pipeline from another system](external-triggers.md).

## Working as a team

[Revoluzen Flow Enterprise](https://revoluzen.io/products/flow-enterprise) adds:

- accounts for your colleagues, with roles
- access for each project
- separate development, test and production servers, with approval
- two-step sign-in and single sign-on
- limits on sessions and IP addresses

## If something goes wrong

| What you see | What to do |
|---|---|
| "Invalid email or password" | Check the email address and the password. |
| Sign-up is closed | An account already exists on this install. Sign in with it. |
| An invitation answers with error 403 | The free edition has one account. Inviting people needs Enterprise. |
