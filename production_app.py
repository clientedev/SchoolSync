import os
import logging
import sys

# Production optimized Flask app for Railway deployment
os.environ['PYTHONIOENCODING'] = 'utf-8'

from flask import Flask
from flask_mail import Mail
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect, generate_csrf
from werkzeug.middleware.proxy_fix import ProxyFix

# Production logging configuration
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(name)s %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
mail = Mail()
login_manager = LoginManager()
csrf = CSRFProtect()

# Create the app
app = Flask(__name__)

# Production configuration
app.secret_key = os.environ.get("SESSION_SECRET") or "fallback-production-key-2024"
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

# Enhanced PostgreSQL configuration for Railway (with SQLite fallback)
database_url = os.environ.get("DATABASE_URL")
if not database_url:
    database_url = "sqlite:///teacher_evaluation.db"
    logging.warning("Using SQLite fallback - set DATABASE_URL for production")

# Fix PostgreSQL URL format if needed
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql://", 1)

if database_url.startswith("postgresql"):
    engine_options = {
        "pool_size": 10,
        "pool_recycle": 300,
        "pool_pre_ping": True,
        "max_overflow": 20,
        "pool_timeout": 30,
        "connect_args": {
            "application_name": "senai_evaluation_system",
            "connect_timeout": 10,
            "client_encoding": "utf8",
        }
    }
else:
    # SQLite não aceita as opções específicas do PostgreSQL.
    # Garante que a pasta do arquivo exista (ex.: volume montado em /data).
    if database_url.startswith("sqlite:////"):
        os.makedirs(os.path.dirname(database_url.replace("sqlite:///", "", 1)), exist_ok=True)
    engine_options = {"pool_pre_ping": True, "connect_args": {"timeout": 30}}

app.config.update({
    "SQLALCHEMY_DATABASE_URI": database_url,
    "SQLALCHEMY_ENGINE_OPTIONS": engine_options,
    "SQLALCHEMY_TRACK_MODIFICATIONS": False,
    
    # File upload configuration
    "UPLOAD_FOLDER": os.environ.get("UPLOAD_FOLDER", "/tmp/uploads"),
    "MAX_CONTENT_LENGTH": 16 * 1024 * 1024,  # 16MB
    
    # Mail configuration - optimized for Railway deployment
    "MAIL_SERVER": os.environ.get('MAIL_SERVER', 'smtp.gmail.com'),
    "MAIL_PORT": int(os.environ.get('MAIL_PORT', 587)),
    "MAIL_USE_TLS": True,  # Always True for modern SMTP
    "MAIL_USE_SSL": False,  # SSL and TLS are mutually exclusive
    "MAIL_USERNAME": os.environ.get('MAIL_USERNAME'),
    "MAIL_PASSWORD": os.environ.get('MAIL_PASSWORD'),
    "MAIL_DEFAULT_SENDER": os.environ.get('MAIL_DEFAULT_SENDER') or os.environ.get('MAIL_USERNAME'),
    "MAIL_TIMEOUT": 120,  # Extended timeout for Railway cloud infrastructure
    "MAIL_ASCII_ATTACHMENTS": True,  # Better Railway compatibility
    "MAIL_MAX_EMAILS": None,  # No limit for Railway
})

# Import database instance from models
from models import db

# Initialize extensions
db.init_app(app)

if database_url.startswith("sqlite"):
    # SQLite não valida chaves estrangeiras por padrão; ativa para manter os vínculos íntegros
    from sqlalchemy import event as _sa_event
    from sqlalchemy.engine import Engine as _SAEngine

    @_sa_event.listens_for(_SAEngine, "connect")
    def _sqlite_fk_pragma(dbapi_connection, connection_record):
        try:
            cur = dbapi_connection.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        except Exception:
            pass
mail.init_app(app)
login_manager.init_app(app)
# Disable CSRF completely for this application - we have other security layers
app.config['WTF_CSRF_ENABLED'] = False
# csrf.init_app(app)  # Commented out CSRF initialization
login_manager.login_view = 'login'  # type: ignore
login_manager.login_message = 'Faça login para acessar esta página.'

@app.context_processor
def inject_globals():
    from datetime import datetime as _dt
    return {"current_year": _dt.now().year}

# CSRF disabled - no need for csrf_token in templates
# @app.context_processor
# def inject_csrf_token():
#     return dict(csrf_token=generate_csrf)

# Create upload directory
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Add a simple route for Railway debugging BEFORE importing complex routes
@app.route('/ping')
def ping():
    """Ultra simple endpoint for Railway debugging"""
    return "PONG - System is alive!", 200

@app.route('/test-email')
def test_email():
    """Diagnóstico do e-mail (somente administrador): status do domínio no Resend e envio de teste.
    Uso: /test-email?to=endereco@exemplo.com"""
    from flask import request, jsonify
    from flask_login import current_user
    if not current_user.is_authenticated or not current_user.is_admin():
        return jsonify({"error": "Acesso restrito ao administrador"}), 403
    from utils import email_diagnostics
    to = request.args.get("to") or current_user.email
    return jsonify(email_diagnostics(to))

# Configure user loader early
@login_manager.user_loader
def load_user(user_id):
    try:
        from models import User
        return User.query.get(int(user_id))
    except:
        return None

# Initialize database and routes
with app.app_context():
    try:
        # Import models first to avoid circular imports
        from models import User
        
        # Test database connection
        try:
            connection = db.engine.connect()
            connection.close()
            logging.info("Database connection successful")
        except Exception as db_error:
            logging.warning(f"Database connection failed: {db_error}")
            # Continue anyway for Railway startup
        
        # Create tables if needed
        try:
            db.create_all()
            from sqlalchemy import text
            try:
                db.session.execute(text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS plain_password VARCHAR(255)'))
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                logging.warning(f"plain_password column migration warning: {e}")
            logging.info("Database tables verified")
        except Exception as table_error:
            logging.warning(f"Table creation failed: {table_error}")
        
        # Create admin user if it doesn't exist
        try:
            admin_username = os.environ.get('ADMIN_USERNAME', 'edilson')
            admin_name = os.environ.get('ADMIN_NAME', 'Edilson')
            admin_email = os.environ.get('ADMIN_EMAIL', 'edilson@senai.br')
            admin_password = os.environ.get('ADMIN_PASSWORD', 'senai103103')
            admin_user = User.query.filter_by(username=admin_username).first()
            if not admin_user:
                admin_user = User()
                admin_user.username = admin_username
                admin_user.name = admin_name
                admin_user.role = 'admin'
                admin_user.email = admin_email
                admin_user.set_password(admin_password)
                db.session.add(admin_user)
                db.session.commit()
                logging.info("Admin user created")
        except Exception as user_error:
            logging.warning(f"Admin user creation failed: {user_error}")
        
        # Import routes after everything is set up
        try:
            import routes
            logging.info("Routes imported successfully")
        except Exception as route_error:
            logging.error(f"Routes import failed: {route_error}")
            import traceback
            logging.error(traceback.format_exc())
        
        logging.info("Application initialized successfully")
        
    except Exception as e:
        logging.error(f"Application initialization error: {e}")
        # Log the full traceback for debugging
        import traceback
        logging.error(traceback.format_exc())
        # Still allow the app to start to see error pages

def _email_startup_check():
    """Registra no log o status do Resend ao iniciar. Se EMAIL_SELFTEST_TO estiver definida, envia um teste."""
    import threading

    def run():
        try:
            with app.app_context():
                from utils import email_diagnostics
                info = email_diagnostics(os.environ.get("EMAIL_SELFTEST_TO"))
                logging.info(f"[email] diagnóstico na inicialização: {info}")
        except Exception as e:
            logging.error(f"[email] diagnóstico falhou: {e}")

    threading.Thread(target=run, daemon=True).start()


if os.environ.get("RESEND_API_KEY"):
    _email_startup_check()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug_mode = os.environ.get('FLASK_ENV') == 'development'
    
    logging.info(f"Starting application on port {port}")
    app.run(host='0.0.0.0', port=port, debug=debug_mode)