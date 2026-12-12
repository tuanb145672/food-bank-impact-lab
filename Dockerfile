# Gateway image with the Microsoft ODBC Driver 18 for SQL Server.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl gnupg ca-certificates unixodbc \
 && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft.gpg \
 && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" > /etc/apt/sources.list.d/mssql.list \
 && apt-get update && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 mssql-tools18 \
 && rm -rf /var/lib/apt/lists/*
ENV PATH="$PATH:/opt/mssql-tools18/bin"
WORKDIR /app
COPY requirements.txt .
COPY requirements-sqlserver.txt .
RUN pip install --no-cache-dir -r requirements-sqlserver.txt
COPY . .
EXPOSE 8000 8001
CMD ["python", "-m", "gateway.web"]
