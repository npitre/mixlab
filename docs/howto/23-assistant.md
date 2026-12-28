# Lesson 23: Mixing with an assistant

An AI assistant that can run commands on your computer, such as Claude
Code, can work in your MixLab session while you do: you ask in plain
words, it makes the change, and you hear it at once.  "Bring the
vocal up 2 dB in the second chorus", "put the backing vocals in a bus
with a little compression", "make the guitar quieter whenever she
sings".

## Let it in

Start MixLab with `--control`:

```bash
mixlab --control demos/nicki-bluhm/nicki-bluhm.mixlab
```

Or, in a session already open, type `:control` and Enter.  Type it
again to close the door.  Only programs run by you, on your computer,
can come in.

## Ask

In another terminal, ask the assistant to work in your MixLab session,
and tell it to read [REMOTE_CONTROL.md](../REMOTE_CONTROL.md) first:
that is where it learns how to.  Then ask for what you want, the way
you would ask a sound engineer sitting next to you.

## What you see

- Each change appears on the status line with who made it and what it
  does: "Claude: Lead vocal up 2 dB at the second chorus".
- Its changes happen between your key presses.  While you are typing in a
  text field or adjusting a value, they are refused: it tries again once
  you are done.
- `:log` lists every change it made.

## You stay in charge

- Its changes are undone like yours, with Ctrl+Z, and they appear in
  `:history` under its name.  `:control-undo` goes straight back to
  before its last change: whatever you changed since is undone with it.
  Ctrl+Y then brings everything back in order, its change first.
- It is told to save only when you ask, and MixLab refuses to quit for it.

## What you learned

- `--control` or `:control` lets an assistant in.
- Its changes are shown, logged, and undone like yours.

This is the last lesson.  The [list of lessons](README.md) and
the [manual](../manual/README.md) are there whenever you need them.
