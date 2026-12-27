import React, { useEffect, useState } from 'react';
import NoteForm from './NoteForm';
import { loadNotes, removeNote } from './api';

/** The whole page: a search box, a form and the list of notes. */
export default function App() {
  const [notes, setNotes] = useState([]);
  const [word, setWord] = useState('');

  const refresh = async () => {
    const found = await loadNotes(word);
    console.log('notes', found);
    setNotes(found);
  };
  const remove = async (id) => {
    await removeNote(id);
    refresh();
  };
  useEffect(() => { refresh(); }, []);

  return (
    <main>
      <h1>Notes</h1>
      <input aria-label="Search" value={word} onChange={(e) => setWord(e.target.value)} />
      <button onClick={refresh}>Search</button>
      <NoteForm onSaved={refresh} />
      <ul>{notes.map((n) => <li key={n.id}>{n.text} <button onClick={() => remove(n.id)}>Delete</button></li>)}</ul>
    </main>
  );
}
