"""
OSS subsystem initialization and configuration.

Coordinates initialization of all OSS subsystems:
- Database (PostgreSQL schema)
- Messaging (Kafka)
- Assurance (metrics, health, alerting)
- Observability (logging, tracing, metrics export)
- Inventory (resource tracking, reconciliation)

Should be called during application startup.
"""

import logging
from typing import Optional, Dict, Any
from uuid import UUID
from dotenv import load_dotenv

from backend.core.config import load_oss_config

DEFAULT_PARTNER_ID = UUID("00000000-0000-4000-8000-000000000001")
DEFAULT_PARTNER_EXTERNAL_ID = "demo-partner"

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)


class OSSSystems:
    """
    Container for all initialized OSS subsystems.
    
    Provides unified access to database, messaging, assurance, observability
    and inventory systems.
    """
    
    def __init__(self):
        """Initialize container."""
        self.database = None
        self.messaging = None
        self.assurance = None
        self.observability = None
        self.inventory = None
        self._initialized = False
    
    def initialize(self, config: Optional[Dict[str, Any]] = None) -> bool:
        """
        Initialize all OSS subsystems.
        
        Args:
            config: Configuration dictionary with keys:
                - db_host, db_port, db_name, db_user, db_password
                - kafka_bootstrap_servers, kafka_client_id, kafka_consumer_group
                - log_level, tracer_name
        
        Returns:
            True if all subsystems initialized successfully
        """
        if self._initialized:
            logger.warning("OSS systems already initialized")
            return True
        
        config = config or self._load_config()
        
        try:
            # Initialize database
            logger.info("Initializing database subsystem...")
            from backend.core.database import initialize_database
            self.database = initialize_database(
                host=config.get("db_host", "localhost"),
                port=config.get("db_port", 5432),
                database=config.get("db_name", "oss"),
                user=config.get("db_user", "postgres"),
                password=config.get("db_password", "postgres")
            )
            logger.info("✓ Database subsystem initialized")

            # Seed default demo partner and bootstrap accounts once (idempotent)
            seed_default_partner()
            seed_default_users()
            
            # Initialize messaging
            logger.info("Initializing messaging subsystem...")
            from backend.core.messaging import initialize_messaging
            self.messaging = initialize_messaging()
            logger.info("✓ Messaging subsystem initialized")
            
            # Initialize observability
            logger.info("Initializing observability subsystem...")
            from backend.core.observability import initialize_observability
            self.observability = initialize_observability(
                service_name=config.get("service_name", "oss")
            )
            logger.info("✓ Observability subsystem initialized")
            
            # Initialize assurance
            logger.info("Initializing assurance subsystem...")
            from backend.assurance.service import initialize_assurance_subsystem
            self.assurance = initialize_assurance_subsystem()
            logger.info("✓ Assurance subsystem initialized")
            
            # Initialize inventory
            logger.info("Initializing inventory subsystem...")
            from backend.inventory.service import initialize_inventory_subsystem
            self.inventory = initialize_inventory_subsystem()
            logger.info("✓ Inventory subsystem initialized")
            
            self._initialized = True
            logger.info("✅ All OSS subsystems initialized successfully")
            return True
        
        except Exception as e:
            logger.error(f"Failed to initialize OSS subsystems: {e}")
            return False
    
    def _load_config(self) -> Dict[str, Any]:
        """
        Load configuration from environment variables.
        
        Returns:
            Configuration dictionary
        """
        return load_oss_config()
    
    def shutdown(self) -> None:
        """Shutdown all subsystems and release resources."""
        if self.messaging:
            try:
                self.messaging.connection.close()
            except Exception as e:
                logger.error(f"Error closing messaging: {e}")
        
        self._initialized = False
        logger.info("OSS systems shutdown")
    
    def health_check(self) -> Dict[str, Any]:
        """
        Check health of all subsystems.
        
        Returns:
            Health status dictionary
        """
        return {
            "initialized": self._initialized,
            "database": bool(self.database),
            "messaging": bool(self.messaging),
            "assurance": bool(self.assurance),
            "observability": bool(self.observability),
            "inventory": bool(self.inventory),
        }


def seed_default_partner() -> None:
    """Seed an active default demo partner idempotently during app bootstrap."""
    try:
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        from backend.core.orm import Partner
        from backend.core.session import api_session

        with api_session() as db:
            db.execute(
                pg_insert(Partner).values(
                    partner_id=DEFAULT_PARTNER_ID,
                    external_partner_id=DEFAULT_PARTNER_EXTERNAL_ID,
                    status="active",
                ).on_conflict_do_nothing()
            )
        logger.info("✓ Default partner seeded: %s (%s)", DEFAULT_PARTNER_EXTERNAL_ID, DEFAULT_PARTNER_ID)
    except Exception as exc:
        logger.warning("Default partner seeding skipped: %s", exc)


def seed_default_users() -> None:
    """Seed default admin and testuser accounts idempotently with first-login password change."""
    try:
        from argon2 import PasswordHasher
        from sqlalchemy import text

        from backend.core.session import api_session

        hasher = PasswordHasher()
        defaults = (
            ("admin", "admin", True, "admin"),
            ("testuser", "testuser", False, "readonly"),
        )
        with api_session() as db:
            for username, password, is_admin, role_key in defaults:
                existing = db.execute(
                    text("SELECT user_id FROM oss.user_account WHERE lower(username) = lower(:username)"),
                    {"username": username},
                ).scalar_one_or_none()
                if existing is None:
                    user_id = db.execute(
                        text("""
                            INSERT INTO oss.user_account (username, password_hash, role_key, is_admin, is_active, must_change_password)
                            VALUES (:username, :password_hash, :role_key, :is_admin, true, true)
                            RETURNING user_id
                        """),
                        {
                            "username": username,
                            "password_hash": hasher.hash(password),
                            "role_key": role_key,
                            "is_admin": is_admin,
                        },
                    ).scalar_one()
                else:
                    user_id = existing
                if not is_admin:
                    db.execute(
                        text("""
                            INSERT INTO oss.user_partner_membership (user_id, partner_id)
                            SELECT :user_id, :partner_id
                            WHERE EXISTS (SELECT 1 FROM oss.partner WHERE partner_id = :partner_id)
                            ON CONFLICT (user_id, partner_id) DO NOTHING
                        """),
                        {"user_id": user_id, "partner_id": DEFAULT_PARTNER_ID},
                    )
        logger.info("✓ Default users seeded: admin, testuser (must_change_password=true)")
    except Exception as exc:
        logger.warning("Default user seeding skipped: %s", exc)


# Global singleton
_oss_systems: Optional[OSSSystems] = None


def get_oss_systems() -> OSSSystems:
    """
    Get or create the global OSS systems container.
    
    Returns:
        OSSSystems instance
    """
    global _oss_systems
    if _oss_systems is None:
        _oss_systems = OSSSystems()
    return _oss_systems


def initialize_oss(config: Optional[Dict[str, Any]] = None) -> bool:
    """
    Initialize OSS subsystems globally.
    
    Should be called once at application startup.
    
    Args:
        config: Optional configuration dictionary
    
    Returns:
        True if successful
    
    Example:
        from backend.core.initialization import initialize_oss
        
        @app.on_event("startup")
        async def startup():
            initialize_oss()
    """
    systems = get_oss_systems()
    return systems.initialize(config)


def shutdown_oss() -> None:
    """
    Shutdown OSS subsystems globally.
    
    Should be called at application shutdown.
    
    Example:
        from backend.core.initialization import shutdown_oss
        
        @app.on_event("shutdown")
        async def shutdown():
            shutdown_oss()
    """
    systems = get_oss_systems()
    systems.shutdown()


# Logging configuration
def configure_logging(level: str = "INFO") -> None:
    """
    Configure OSS logging.
    
    Args:
        level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
    """
    from backend.core.logging_json import configure_json_logging

    configure_json_logging(level.upper())
    
    # Set specific loggers
    logging.getLogger("oss").setLevel(level.upper())
    logging.getLogger("kafka").setLevel("WARNING")  # Kafka client is verbose
    logging.getLogger("psycopg").setLevel("WARNING")  # PostgreSQL is verbose


if __name__ == "__main__":
    # Test initialization
    configure_logging("DEBUG")
    
    if initialize_oss():
        systems = get_oss_systems()
        print("Health status:", systems.health_check())
        systems.shutdown()
    else:
        print("Failed to initialize OSS systems")
