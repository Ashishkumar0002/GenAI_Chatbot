FROM python:3.12-slim
RUN pip install --no-cache-dir numpy pandas matplotlib
COPY runner.py /runner.py
ENV MPLBACKEND=Agg MPLCONFIGDIR=/tmp
USER 65534:65534
CMD ["python", "/runner.py"]
