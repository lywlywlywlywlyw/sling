---
name: fix
description: Diagnose and fix a described failure, verifying with a test
---
Diagnose and fix the reported problem:

$ARGUMENTS

Method:
1. Reproduce or locate the failure with the least work possible (read the
   error, run the failing command, open the file).
2. State the root cause in one sentence before touching anything.
3. Fix the cause, not the symptom. No unrequested refactors.
4. Verify: rerun the failing command or a test that covers it, and show the
   output.

If you cannot verify the fix, say exactly what remains unverified.
