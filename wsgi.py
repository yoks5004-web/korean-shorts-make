"""Render/gunicorn 진입점: gunicorn wsgi:app"""

import logging
import os

from webapp import create_app

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()

if __name__ == "__main__":  # 내 컴퓨터에서 실행: python wsgi.py → http://localhost:5000
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False, threaded=True)
