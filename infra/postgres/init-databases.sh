#!/bin/bash
# Runs once on first start of the postgres volume: one database and one login per service.
# Each login owns only its own database, and PUBLIC cannot connect, so services cannot share data stores.
set -euo pipefail

for svc in auth customer account transaction notification ai; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<-EOSQL
	CREATE USER ${svc}_user WITH PASSWORD '${SERVICE_DB_PASSWORD}';
	CREATE DATABASE ${svc}_db OWNER ${svc}_user;
	REVOKE ALL ON DATABASE ${svc}_db FROM PUBLIC;
EOSQL
done
