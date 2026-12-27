import React, { useState } from 'react';
import { saveNote } from './api';

/** The box where a new note is typed. */
export default function NoteForm({ onSaved }) {
  const [text, setText] = useState('');
  const [problem, setProblem] = useState('');

  const submit = async (event) => {
    event.preventDefault();
    try {
      await saveNote(text);
      setText('');
      onSaved();
    } catch (error) {
      setProblem(error.message);
    }
  };

  return (
    <form onSubmit={submit}>
      <textarea value={text} onChange={(e) => setText(e.target.value)} />
      <button type="submit">Save note</button>
      {problem && <p role="alert">{problem}</p>}
    </form>
  );
}
