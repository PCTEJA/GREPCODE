def send_with_retry(send, attempts=3):
    for attempt in range(attempts):
        try:
            return send()
        except TimeoutError:
            if attempt == attempts - 1:
                raise
