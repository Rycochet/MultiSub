"""For HEALTHCHECK, as the image has no shell or curl. Fails unless the service says that it is well."""
import http.client
import sys

try:
    c = http.client.HTTPConnection('127.0.0.1', 8080, timeout=8)
    c.request('GET', '/health')
    r = c.getresponse()
    print(r.status, r.read(300).decode(errors='replace'))
    sys.exit(r.status != 200)
except (OSError, http.client.HTTPException) as e:
    sys.exit(f'no answer: {e}')
