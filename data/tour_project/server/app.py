"""The web server: turns requests from the browser into calls to the notebook."""

import json

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from server.notebook import Notebook
from server.store import Store

app = FastAPI(title="Notes")
notebook = Notebook(Store())


class NewNote(BaseModel):
    text: str


@app.get("/api/notes")
def list_notes(search: str = ""):
    """All notes, or those that contain a word."""
    return notebook.find(search)


@app.post("/api/notes", status_code=201)
def add_note(note: NewNote):
    """Keep a new note."""
    try:
        return notebook.add(note.text)
    except ValueError as error:
        raise HTTPException(400, str(error))


@app.delete("/api/notes/{note_id}", status_code=204)
def delete_note(note_id: int):
    """Throw a note away."""
    notebook.remove(note_id)
