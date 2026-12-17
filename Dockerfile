FROM python:3.12-slim

# HF Spaces runs containers as uid 1000; harmless elsewhere
RUN useradd -m -u 1000 appuser
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
# Bake the small U2NetP model (~4.7 MB) into the image so cold starts
# don't depend on a runtime download.
RUN mkdir -p models && python -c "import urllib.request; urllib.request.urlretrieve('https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx','models/u2netp.onnx')" \
    && chown -R appuser:appuser /app

USER appuser
# 7860 = HF Spaces default; Render/Koyeb inject $PORT which app.py honours
ENV PORT=7860
EXPOSE 7860
CMD ["python", "app.py"]
