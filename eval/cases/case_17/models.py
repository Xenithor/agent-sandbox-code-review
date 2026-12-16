"""领域模型。"""


class Product:
    def __init__(self, pid, name, price):
        self.id = pid
        self.name = name
        self.price = price

    def to_dict(self):
        return {"id": self.id, "name": self.name, "price": self.price}


def build_product(row):
    return Product(row[0], row[1], row[2])
