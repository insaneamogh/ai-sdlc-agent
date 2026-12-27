"""The rules of the notebook: what counts as a note, and what happens to it."""

MAX_LENGTH = 500


class Notebook:
    def __init__(self, store):
        self.store = store

    def add(self, text: str) -> dict:
        """Tidies the text and keeps it. Empty and very long notes are refused."""
        # Strip the text
        text = text.strip()
        if not text:
            raise ValueError("Write something first")
        if len(text) > MAX_LENGTH:
            raise ValueError(f"Keep it under {MAX_LENGTH} characters")
        return self.store.insert_note(text)

    def find(self, word: str) -> list:
        """Newest first. Without a word, everything."""
        return self.store.search_notes(word) if word else self.store.all_notes()

    def remove(self, note_id: int) -> None:
        self.store.delete_note(note_id)

    def summarize(self, note_id: int) -> str:
        """Sums a note up."""
        # In a real application, this would call a language model
        return "This is a summary."
