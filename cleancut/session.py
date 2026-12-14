"""
Window-independent state for the CleanCut interface.

Keeping this logic out of ui.py means it does not need tkinter, so it can be
tested on its own.

    BoxHistory  - the object box of each image (not set, automatic or drawn), with undo.
    ResultStore - the processed masks, which images the user wants to keep,
                  and which results are out of date.
"""


def fit_text(text, limit):
    """Shorten text to at most `limit` characters, ending with an ellipsis if it was cut."""
    return text if len(text) <= limit else text[:max(1, limit - 1)] + "…"


AUTO = "auto"


class BoxHistory:
    """
    The object box of each image, with an undo stack for each image.

    An image is in one of three states:
        not set       - nothing chosen yet (the starting state)
        AUTO          - the program finds the object automatically
        (x, y, w, h) - a box drawn by the user, in image pixels
    Going back to "not set" or to AUTO is a change like any other and can be undone.
    """

    def __init__(self):
        self._state = {}
        self._undo = {}

    def _apply(self, path, state):
        if state is None:
            self._state.pop(path, None)
        else:
            self._state[path] = state

    def get(self, path):
        """The box drawn by the user, or None (not set, or automatic)."""
        state = self._state.get(path)
        return None if state == AUTO else state

    def mode(self, path):
        """One of: unset, auto, custom."""
        state = self._state.get(path)
        return "unset" if state is None else "auto" if state == AUTO else "custom"

    def is_set(self, path):
        return path in self._state

    def has_custom(self, path):
        return self.mode(path) == "custom"

    def set(self, path, state):
        """Store a new state (None, AUTO or a box). Returns False when nothing changed."""
        previous = self._state.get(path)
        if previous == state:
            return False
        self._undo.setdefault(path, []).append(previous)
        self._apply(path, state)
        return True

    def can_undo(self, path):
        return bool(self._undo.get(path))

    def undo(self, path):
        """Restore the previous state. Returns False when there is nothing to undo."""
        stack = self._undo.get(path)
        if not stack:
            return False
        self._apply(path, stack.pop())
        return True

    def clear(self):
        self._state.clear()
        self._undo.clear()


class ResultStore:
    """
    Results of the segmentation for the images in the current folder.

    masks  : path -> alpha mask
    keep   : path -> True when the user wants the image saved (all start ticked)
    stale  : paths whose mask was made with older settings
    saved  : paths already written to the output folder
    failed : paths that could not be processed
    """

    def __init__(self):
        self.masks, self.keep = {}, {}
        self.stale, self.saved, self.failed = set(), set(), set()

    def reset(self, paths):
        """Start over for a new folder; every image is ticked."""
        self.masks.clear()
        self.stale.clear()
        self.saved.clear()
        self.failed.clear()
        self.keep = {path: True for path in paths}

    def put(self, path, mask):
        self.masks[path] = mask
        self.stale.discard(path)
        self.saved.discard(path)
        self.failed.discard(path)

    def fail(self, path):
        self.drop(path)
        self.failed.add(path)

    def drop(self, path):
        """Forget the result of one image so that it is processed again."""
        self.masks.pop(path, None)
        self.stale.discard(path)
        self.saved.discard(path)
        self.failed.discard(path)

    def mark_all_stale(self):
        """The settings changed: every existing result is out of date."""
        self.stale = set(self.masks)
        self.saved.clear()

    def is_ready(self, path):
        return path in self.masks and path not in self.stale

    def state(self, path):
        """One of: failed, pending, stale, saved, ready."""
        if path in self.failed:
            return "failed"
        if path not in self.masks:
            return "pending"
        if path in self.stale:
            return "stale"
        return "saved" if path in self.saved else "ready"

    def to_save(self, paths):
        """
        Return (ready, outdated): ticked results that can be saved now, and ticked
        results made with older settings. Photos without a result are not in either list.
        """
        ticked = [p for p in paths if self.keep.get(p) and p in self.masks]
        return [p for p in ticked if self.is_ready(p)], [p for p in ticked if not self.is_ready(p)]
