class Store:
    def save(self, item):
        self.check(item)

    def check(self, item):
        if item:
            self.save(None)
