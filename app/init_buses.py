from os import environ

from flask import current_app
from sqlalchemy.exc import IntegrityError

from .models import AuthToken, TempToken, WalkingBus, db


def init_walking_buses():
    buses_env = environ.get('WALKING_BUSES', '').strip()
    
    if not buses_env:
        current_app.config['CONFIGURED_BUS_IDS'] = []
        return False
    
    # Store configured bus IDs for later use
    bus_definitions = buses_env.split(',')
    configured_bus_ids = []
    is_multi_bus = len(bus_definitions) > 1
    
    with db.session.no_autoflush:
        for bus_def in bus_definitions:
            try:
                bus_id, name, password = bus_def.split(':')
                bus_id = int(bus_id)
                configured_bus_ids.append(bus_id)
                
                existing_bus = WalkingBus.query.filter_by(id=bus_id).with_for_update().first()
                if existing_bus:
                    if existing_bus.password != password:
                        # Einmalig beim Wechsel, in derselben Transaktion wie das neue Passwort.
                        for token in AuthToken.query.filter_by(walking_bus_id=bus_id, is_active=True):
                            token.invalidate("Password changed")
                        TempToken.query.filter_by(walking_bus_id=bus_id).delete()
                    existing_bus.name = name
                    existing_bus.password = password
                else:
                    new_bus = WalkingBus(
                        id=bus_id,
                        name=name, 
                        password=password
                    )
                    db.session.add(new_bus)
                    
            except (ValueError, TypeError):
                current_app.logger.warning("Invalid bus definition in WALKING_BUSES")
                continue
        
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            print("Database error during bus initialization")
        
        # Store configured bus IDs in app config for use in routes
        current_app.config['CONFIGURED_BUS_IDS'] = configured_bus_ids
        
        return is_multi_bus

