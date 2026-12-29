"""Local-only content idea planner. No generation, provider, or account access."""
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

MODELS = ('Goth', 'MILF', 'Korčuliarka')
TYPES = ('Post', 'Story', 'Reel', 'Hovoriace')
PRIORITIES = ('Nízka', 'Normálna', 'Vysoká')
STATUSES = ('Plánované', 'Rozpracované', 'Hotové')
FIELDS = {'model', 'type', 'title', 'notes', 'priority', 'status', 'due'}
MAX_ITEMS = 2000
MAX_NOTE_LENGTH = 20000

class TodoError(ValueError):
    """Safe user-readable input or stale state error; never echoes raw data."""

def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')

def text(value, limit, required=False, multiline=False):
    if not isinstance(value, str):
        raise TodoError('Neplatný text.')
    value = value.strip()
    if (required and not value) or len(value) > limit:
        raise TodoError('Text je prázdny alebo príliš dlhý.')
    if any(ord(c) < 32 and not (multiline and c in '\n\r\t') for c in value):
        raise TodoError('Text obsahuje nepovolený znak.')
    return value

def validate(item):
    if not isinstance(item, dict) or set(item) != FIELDS:
        raise TodoError('Neplatné polia úlohy.')
    result = {}
    for key, choices in [('model', MODELS), ('type', TYPES), ('priority', PRIORITIES), ('status', STATUSES)]:
        val = item[key]
        if not isinstance(val, str) or val not in choices:
            raise TodoError('Neplatná voľba úlohy.')
        result[key] = val
    result['title'] = text(item['title'], 180, required=True)
    result['notes'] = text(item['notes'], 3000, multiline=True)
    due = text(item['due'], 10)
    if due:
        try:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', due):
                raise ValueError()
            date.fromisoformat(due)
        except ValueError:
            raise TodoError('Neplatný termín.') from None
    result['due'] = due
    return result

class TodoStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.notes_path = self.path.with_name("model-notes.json")

    def _load(self):
        try:
            if self.path.is_symlink():
                raise ValueError()
            if not self.path.exists():
                return {'version': 1, 'items': []}
            obj = json.loads(self.path.read_text(encoding='utf-8-sig'))
            if set(obj) != {'version', 'items'} or obj['version'] != 1 or not isinstance(obj['items'], list):
                raise ValueError()
            if len(obj['items']) > MAX_ITEMS:
                raise ValueError()
            ids = set()
            for row in obj['items']:
                if not isinstance(row, dict) or set(row) != FIELDS | {'id', 'created_at', 'updated_at'}:
                    raise ValueError()
                if not isinstance(row['id'], str) or not re.fullmatch(r'[0-9a-f]{32}', row['id']) or row['id'] in ids:
                    raise ValueError()
                ids.add(row['id'])
                for key in ('created_at', 'updated_at'):
                    if not isinstance(row[key], str) or datetime.fromisoformat(row[key]).tzinfo is None:
                        raise ValueError()
                validate({key: row[key] for key in FIELDS})
            return obj
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise TodoError('To-do súbor sa nepodarilo bezpečne načítať. Nebol prepísaný.') from None

    def _save(self, obj):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=self.path.parent,
                                               prefix='.todo-', suffix='.tmp', delete=False) as out:
                tmp = Path(out.name)
                json.dump(obj, out, ensure_ascii=False, indent=2)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
        except OSError:
            raise TodoError('Úlohu sa nepodarilo uložiť. Skús znova.') from None
        finally:
            if tmp and tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def _load_notes(self):
        """Independent, per-model plain-text notes. Never modifies the old tasks."""
        try:
            p = self.notes_path
            if p.is_symlink() or p.parent.is_symlink():
                raise ValueError()
            if not p.exists():
                return {'version': 1, 'notes': {m: {'text': '', 'revision': 0} for m in MODELS}}
            if p.stat().st_size > 600000:
                raise ValueError()
            obj = json.loads(p.read_text(encoding='utf-8-sig'))
            if set(obj) != {'version','notes'} or obj['version'] != 1 or not isinstance(obj['notes'], dict) or set(obj['notes']) != set(MODELS):
                raise ValueError()
            for row in obj['notes'].values():
                if not isinstance(row, dict) or set(row) != {'text','revision'} or type(row['revision']) is not int or row['revision'] < 0:
                    raise ValueError()
                self._note_text(row['text'])
            return obj
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise TodoError('Poznámky sa nepodarilo bezpečne načítať. Súbor nebol prepísaný.') from None

    @staticmethod
    def _note_text(value):
        if not isinstance(value, str) or len(value) > MAX_NOTE_LENGTH or any(ord(c) < 32 and c not in '\n\r\t' for c in value):
            raise TodoError('Neplatná alebo príliš dlhá poznámka.')
        return value

    def _save_notes(self, obj):
        p = self.notes_path
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            if p.is_symlink() or p.parent.is_symlink():
                raise OSError()
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=p.parent, prefix='.notes-', suffix='.tmp', delete=False) as out:
                tmp = Path(out.name)
                json.dump(obj, out, ensure_ascii=False, indent=2)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, p)
        except OSError:
            raise TodoError('Poznámku sa nepodarilo uložiť. Skús znova.') from None
        finally:
            if tmp and tmp.exists():
                try: tmp.unlink()
                except OSError: pass

    def _change_note(self, request):
        if request.get('action') == 'read-notes' and set(request) == {'action'}:
            return self._load_notes()
        if set(request) != {'action','model','text','expected_revision'} or request.get('action') != 'save-note':
            raise TodoError('Neplatná operácia poznámok.')
        model, expected = request['model'], request['expected_revision']
        if not isinstance(model, str) or model not in MODELS or type(expected) is not int or expected < 0:
            raise TodoError('Neplatná modelka alebo verzia poznámky.')
        value = self._note_text(request['text'])
        obj = self._load_notes()
        row = obj['notes'][model]
        if row['revision'] != expected:
            raise TodoError('Poznámku medzitým zmenilo iné okno. Skopíruj si text a obnov stránku.')
        if row['text'] != value:
            row.update(text=value, revision=expected+1)
            self._save_notes(obj)
        return obj

    def read(self):
        with self.lock:
            return self._load()

    def change(self, request):
        if not isinstance(request, dict):
            raise TodoError('Neplatná operácia.')
        action = request.get('action')
        with self.lock:
            if action in ('read-notes', 'save-note'):
                return self._change_note(request)
            obj = self._load()
            items = obj['items']
            if action == 'add' and set(request) == {'action', 'item'}:
                if len(items) >= MAX_ITEMS:
                    raise TodoError('Zoznam dosiahol maximálny počet úloh.')
                item = validate(request['item'])
                stamp = now()
                items.append(dict(item, id=uuid.uuid4().hex, created_at=stamp, updated_at=stamp))
            elif action in ('update', 'delete'):
                required = {'action', 'id', 'expected_updated_at'} | ({'item'} if action == 'update' else set())
                if set(request) != required or not isinstance(request['id'], str) or not isinstance(request['expected_updated_at'], str):
                    raise TodoError('Neplatná operácia.')
                row = next((x for x in items if x['id'] == request['id']), None)
                if row is None or request['expected_updated_at'] != row['updated_at']:
                    raise TodoError('Úloha sa medzitým zmenila alebo bola odstránená. Obnov zoznam.')
                if action == 'delete':
                    items.remove(row)
                else:
                    item = validate(request['item'])
                    row.update(item, updated_at=now())
            else:
                raise TodoError('Neplatná operácia.')
            self._save(obj)
            return obj

_stores = {}
_stores_lock = threading.Lock()

def for_root(root):
    key = Path(root).resolve()
    with _stores_lock:
        if key not in _stores:
            _stores[key] = TodoStore(key / 'data' / 'todo.json')
        return _stores[key]
