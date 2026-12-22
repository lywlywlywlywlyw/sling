---
name: summarize
description: Summarize a file or directory into a structured overview
allowed_tools:
  - read_file
  - glob_file
  - list
---
Summarize the target below into a structured overview:

$ARGUMENTS

Output format:
## What it is
(one paragraph)
## Structure
(key files/parts with one line each)
## Key details
(versions, entry points, constraints worth remembering)
## Watch out for
(caveats, dead ends, fragile spots you noticed)

Read what you need first; never invent contents.
