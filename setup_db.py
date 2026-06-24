import os
from app import app, db, seed_database

def setup():
    # In Flask-SQLAlchemy, the database URI 'sqlite:///sample.db' places it under the 'instance/' directory.
    db_dir = 'instance'
    db_path = os.path.join(db_dir, 'sample.db')
    
    # Ensure instance directory exists
    if not os.path.exists(db_dir):
        os.makedirs(db_dir)
        print(f"Created directory: {db_dir}")
        
    # Remove existing database file if present
    if os.path.exists(db_path):
        print(f"Removing existing database at {db_path}...")
        os.remove(db_path)
        
    print("Creating database tables...")
    with app.app_context():
        db.create_all()
        print("Seeding database...")
        seed_database()
        print("Database 'sample.db' created and seeded successfully!")

if __name__ == '__main__':
    setup()
