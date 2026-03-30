# Ingreso de Productos

## Ejecutar local

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Abrir:

- http://127.0.0.1:8000
