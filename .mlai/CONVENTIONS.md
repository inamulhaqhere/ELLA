# Conventions

## Guards (added after a mistake repeated)
- Never report success while a current check fails; name the failing check in the final message.
- Report a test, build or fix as passing only after running it in the same task; quote the command and its result, and write "Not verified:" otherwise.
- Fix overflow, clipped text, overlap and low contrast that the browser check reports before calling UI work done.
