# Lesson 9: Scenes

A scene is a named set of values that you use at several places in the
song: a "Quiet" setting for every verse, a "Big" one for every chorus,
a "Talk" one for every time the singer speaks between songs.  Change
the scene once, and every place that uses it follows.

This lesson builds on [lesson 8](08-automation.md).

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Make a scene

The verses should be quieter, with less bass and drums:

1. Press `1` to go to Vocals 1.
2. Press Shift+S.  A list of scenes opens; this song has none yet, so
   choose "New scene..." and press Enter.
3. Name it "Quiet" and press Enter.
4. MixLab asks until which marker; Enter takes the next one.

The status line says: "Quiet for M1-M2 (no values yet: Shift+E to the
scene, then adjust)".  The scene is in place, but it holds no values
yet.

## Give it values

1. Select the Bass in the tracks view.  (If a pan is what you changed
   last, press `=` then `-`, so that Shift+E is about the volume.)
2. Press Shift+E until the status line says "edits go to: Quiet
   scene: all uses".
3. Press `-` a few times.  The status line says "(Quiet scene: all
   uses)".
4. Do the same with the Drums bus.

Shift+E is needed because a value can go to several places at the same
spot: the scene, this use of it, or the whole song.  It always says
where the next change goes.

## Use it again

Go to the next verse's marker (make one there if needed, as in lesson
4), press Shift+S, and choose "Quiet" in the list this time.  Then
choose until which marker.  The second verse is quiet too.

Now change the scene, from either verse, with Shift+E on "all uses":
both verses change.

## Only here

Sometimes one verse needs a little more bass than the others.  Go
there, press Shift+E until it says "Quiet at M1 only", then adjust:
that use alone changes, and the scene stays as it was for the others.

## See your scenes

From the tracks view, press Right until you reach the scenes view.  It
lists each scene, how many values it holds, and where it is used.
Enter on a scene shows its values; you can change them there too.

## What you learned

- Shift+S applies a scene from a marker until another.
- Shift+E chooses whether a change goes to the scene, to this use, or
  elsewhere.
- One scene, used many times, changes everywhere at once.

Next: [Lesson 10: Linking values](10-linking.md).
