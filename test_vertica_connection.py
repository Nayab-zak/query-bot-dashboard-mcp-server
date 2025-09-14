import os
from vertica_python import connect
from dotenv import load_dotenv

# Load environment variables from .env
load_dotenv()

conn_info = {
    'host': os.getenv('VERTICA_HOST'),
    'port': int(os.getenv('VERTICA_PORT', 5433)),
    'user': os.getenv('VERTICA_USER'),
    'password': os.getenv('VERTICA_PASSWORD'),
    'database': os.getenv('VERTICA_DATABASE'),
    'read_timeout': int(os.getenv('VERTICA_READ_TIMEOUT', 600)),
    'connection_timeout': int(os.getenv('VERTICA_CONNECTION_TIMEOUT', 500)),
    'ssl': os.getenv('VERTICA_SSL', 'false').lower() == 'true',
}

try:
    with connect(**conn_info) as connection:
        cur = connection.cursor()
        cur.execute("SELECT version();")
        result = cur.fetchone()
        print("Connected! Vertica version:", result[0])
except Exception as e:
    print("Connection failed:", e)
