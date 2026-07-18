from sqlalchemy.orm import Session

from app.exceptions import NotFoundError
from app.models.models import Sale, User


class SaleService:
    def __init__(self, db: Session):
        self.db = db

    def create_sale(self, user_id: str, brand: str, earning: float) -> Sale:
        user = self.db.query(User).filter(User.id == user_id).first()
        if not user:
            raise NotFoundError(f"User {user_id} not found")

        sale = Sale(user_id=user_id, brand=brand, earning=earning)
        self.db.add(sale)
        self.db.commit()
        self.db.refresh(sale)
        return sale

    def get_sale(self, sale_id: str) -> Sale:
        sale = self.db.query(Sale).filter(Sale.id == sale_id).first()
        if not sale:
            raise NotFoundError(f"Sale {sale_id} not found")
        return sale

    def list_sales(self, user_id: str = None):
        q = self.db.query(Sale)
        if user_id:
            q = q.filter(Sale.user_id == user_id)
        return q.order_by(Sale.created_at.asc()).all()


class UserService:
    def __init__(self, db: Session):
        self.db = db

    def create_user(self, name: str) -> User:
        existing = self.db.query(User).filter(User.name == name).first()
        if existing:
            return existing
        user = User(name=name)
        self.db.add(user)
        self.db.commit()
        self.db.refresh(user)
        return user

    def get_user(self, user_id: str) -> User:
        user = self.db.query(User).filter(User.id == user_id).first()
        if not user:
            raise NotFoundError(f"User {user_id} not found")
        return user
