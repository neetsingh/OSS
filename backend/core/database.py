"""
Database schema and migration management for OSS.

Provides utilities for schema creation, migrations, and connection pooling.
Implements the data model for orders, inventory, metrics, incidents and SLOs.
"""

import os
import logging
import psycopg
from sqlalchemy import URL, column, func, insert, select, table
from typing import Optional, List, Dict, Any

from backend.core.session import session_for

logger = logging.getLogger(__name__)


class DatabaseManager:
    """
    Manages OSS database schema and migrations.
    
    Attributes:
        host (str): PostgreSQL server hostname
        port (int): PostgreSQL server port
        database (str): Database name
        user (str): Database user
        password (str): Database password
    """
    
    def __init__(
        self,
        host: str = "localhost",
        port: int = 5436,
        database: str = "oss",
        user: str = "postgres",
        password: str = "postgres"
    ):
        """Initialize database connection parameters."""
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password
    
    def get_connection(self) -> psycopg.Connection:
        """
        Create a database connection.
        
        Returns:
            psycopg.Connection instance
        
        Raises:
            psycopg.Error: If connection fails
        """
        return psycopg.connect(
            host=self.host,
            port=self.port,
            dbname=self.database,
            user=self.user,
            password=self.password
        )

    def get_session(self):
        """Create a session using this manager's database settings."""
        return session_for(URL.create(
            "postgresql+psycopg", host=self.host, port=self.port, database=self.database,
            username=self.user, password=self.password,
        ))
    
    def create_schema(self) -> bool:
        """
        Create the complete OSS database schema.
        
        Returns:
            True if successful, False otherwise
        """
        try:
            conn = self.get_connection()
            with conn.cursor() as cur:
                # Create orders table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS orders (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        order_id UUID NOT NULL UNIQUE,
                        partner_id UUID NOT NULL,
                        client_order_id VARCHAR(200) NOT NULL,
                        product_ref VARCHAR(200) NOT NULL,
                        device_ref VARCHAR(200) NOT NULL,
                        status VARCHAR(50) DEFAULT 'pending',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(partner_id, client_order_id)
                    );
                """)
                
                # Create inventory records table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS inventory_records (
                        resource_id VARCHAR(200) PRIMARY KEY,
                        resource_type VARCHAR(100) NOT NULL,
                        name VARCHAR(200) NOT NULL,
                        state VARCHAR(50) DEFAULT 'planned',
                        external_id VARCHAR(200),
                        source VARCHAR(100),
                        first_observed TIMESTAMP,
                        last_observed TIMESTAMP,
                        validity_start TIMESTAMP,
                        validity_end TIMESTAMP,
                        is_valid BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_inventory_type ON inventory_records(resource_type);
                    CREATE INDEX IF NOT EXISTS idx_inventory_state ON inventory_records(state);
                """)
                
                # Create resource links table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS resource_links (
                        source_resource_id VARCHAR(200) NOT NULL,
                        target_resource_id VARCHAR(200) NOT NULL,
                        link_type VARCHAR(100) NOT NULL,
                        external_id VARCHAR(200),
                        source VARCHAR(100),
                        observed_time TIMESTAMP,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (source_resource_id, target_resource_id, link_type)
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_links_source 
                        ON resource_links(source_resource_id);
                    CREATE INDEX IF NOT EXISTS idx_links_target 
                        ON resource_links(target_resource_id);
                """)
                
                # Create metrics table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS metrics (
                        id BIGSERIAL PRIMARY KEY,
                        metric_name VARCHAR(200) NOT NULL,
                        value DOUBLE PRECISION NOT NULL,
                        labels JSONB,
                        source VARCHAR(100),
                        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_metrics_name 
                        ON metrics(metric_name);
                    CREATE INDEX IF NOT EXISTS idx_metrics_time 
                        ON metrics(timestamp DESC);
                    CREATE INDEX IF NOT EXISTS idx_metrics_name_time 
                        ON metrics(metric_name, timestamp DESC);
                    CREATE INDEX IF NOT EXISTS idx_metrics_labels 
                        ON metrics USING GIN(labels);
                """)
                
                # Create incidents table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS incidents (
                        id VARCHAR(200) PRIMARY KEY,
                        severity VARCHAR(50),
                        title VARCHAR(500),
                        description TEXT,
                        affected_partners TEXT[],
                        affected_customers TEXT[],
                        created_at TIMESTAMP,
                        resolved_at TIMESTAMP,
                        root_cause TEXT,
                        status VARCHAR(50) DEFAULT 'open'
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_incidents_severity 
                        ON incidents(severity);
                    CREATE INDEX IF NOT EXISTS idx_incidents_created 
                        ON incidents(created_at DESC);
                """)
                
                # Create SLO definitions table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS slo_targets (
                        id SERIAL PRIMARY KEY,
                        name VARCHAR(200) NOT NULL,
                        metric_name VARCHAR(200) NOT NULL,
                        target_percentage DOUBLE PRECISION,
                        measurement_window_days INT,
                        partner_id UUID,
                        region VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                
                # Create service instances table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS service_instance (
                        service_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        partner_id UUID NOT NULL,
                        product_ref VARCHAR(200) NOT NULL,
                        protected_device_ref VARCHAR(200) NOT NULL,
                        configuration_state VARCHAR(50),
                        connection_verification_state VARCHAR(50),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_service_partner 
                        ON service_instance(partner_id);
                """)
                
                # Create alerts/notifications table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS alerts (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        incident_id VARCHAR(200) REFERENCES incidents(id),
                        alert_type VARCHAR(100),
                        message TEXT,
                        severity VARCHAR(50),
                        is_notified BOOLEAN DEFAULT FALSE,
                        notified_at TIMESTAMP,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_alerts_incident 
                        ON alerts(incident_id);
                    CREATE INDEX IF NOT EXISTS idx_alerts_notified 
                        ON alerts(is_notified);
                """)
                
                # Create audit log table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id BIGSERIAL PRIMARY KEY,
                        entity_type VARCHAR(100),
                        entity_id VARCHAR(200),
                        action VARCHAR(100),
                        actor_id UUID,
                        changes JSONB,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    
                    CREATE INDEX IF NOT EXISTS idx_audit_entity 
                        ON audit_logs(entity_type, entity_id);
                    CREATE INDEX IF NOT EXISTS idx_audit_created 
                        ON audit_logs(created_at DESC);
                """)
                
                conn.commit()
                logger.info("Database schema created successfully")
                return True
        
        except Exception as e:
            logger.error(f"Failed to create schema: {e}")
            return False
        finally:
            conn.close()
    
    def drop_schema(self, confirm: bool = False) -> bool:
        """
        Drop all OSS tables (DESTRUCTIVE).
        
        Args:
            confirm: Require explicit confirmation
        
        Returns:
            True if successful
        """
        if not confirm:
            logger.warning("Schema drop requires confirm=True")
            return False
        
        try:
            conn = self.get_connection()
            with conn.cursor() as cur:
                tables = [
                    "audit_logs",
                    "alerts",
                    "service_instance",
                    "slo_targets",
                    "incidents",
                    "metrics",
                    "resource_links",
                    "inventory_records",
                    "orders"
                ]
                
                for table in tables:
                    cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
                
                conn.commit()
                logger.warning("Database schema dropped")
                return True
        
        except Exception as e:
            logger.error(f"Failed to drop schema: {e}")
            return False
        finally:
            conn.close()
    
    def get_schema_version(self) -> Optional[str]:
        """
        Get current schema version.
        
        Returns:
            Version string or None if not versioned
        """
        try:
            with self.get_session() as session:
                metadata = table("schema_meta", column("key"), column("value"))
                return session.execute(
                    select(metadata.c.value).where(metadata.c.key == "version")
                ).scalar_one_or_none()
        except Exception as e:
            logger.debug(f"Schema version query failed: {e}")
            return None
    
    def run_migration(self, migration_name: str, sql: str) -> bool:
        """
        Run a migration script.
        
        Args:
            migration_name: Name of migration
            sql: SQL to execute
        
        Returns:
            True if successful
        """
        try:
            with self.get_session() as session:
                session.connection().exec_driver_sql(sql)
                migrations = table("schema_migrations", column("name"), column("executed_at"))
                session.execute(insert(migrations).values(
                    name=migration_name, executed_at=func.current_timestamp(),
                ))
                logger.info(f"Migration executed: {migration_name}")
                return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False


def initialize_database(
    host: str = None,
    port: int = None,
    database: str = None,
    user: str = None,
    password: str = None
) -> DatabaseManager:
    """
    Initialize database and create schema.
    
    Args:
        host: PostgreSQL hostname (defaults to env var OSS_DB_HOST or 'localhost')
        port: PostgreSQL port (defaults to env var OSS_DB_PORT or 5436)
        database: Database name (defaults to env var OSS_DB_NAME or 'oss')
        user: Database user (defaults to env var OSS_DB_USER or 'postgres')
        password: Database password (defaults to env var OSS_DB_PASSWORD or 'postgres')
    
    Returns:
        DatabaseManager instance
    """
    # Use env variables if parameters not provided
    if host is None:
        host = os.environ.get('OSS_DB_HOST', 'localhost')
    if port is None:
        port = int(os.environ.get('OSS_DB_PORT', 5436))
    if database is None:
        database = os.environ.get('OSS_DB_NAME', 'oss')
    if user is None:
        user = os.environ.get('OSS_DB_USER', 'postgres')
    if password is None:
        password = os.environ.get('OSS_DB_PASSWORD', 'postgres')
    
    db = DatabaseManager(host, port, database, user, password)
    
    # Create schema if not exists
    db.create_schema()
    
    logger.info("Database subsystem initialized")
    return db
