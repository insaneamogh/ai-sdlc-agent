# Notes

A small app for keeping notes. You type a note in the browser, and it is kept in a database on the server.

This project exists to be explored: it has a screen, a server, a database, tests, a container and a few mistakes made on purpose.

## Start it

```
pip install -r requirements.txt
uvicorn server.app:app --reload
cd web && npm install && npm run dev
```
