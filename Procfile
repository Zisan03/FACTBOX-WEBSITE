web: flask db upgrade && gunicorn --workers 1 --worker-class gthread --threads 4 --timeout 60 wsgi:app
