import xat

from .api import users


class UserTests(xat.TestCase):
    def test_create_get_delete(self):
        name = self.ctx.uid("user")
        r = users.create(name=name)
        r.expect_status(201)
        user = r.data
        self.defer_quiet(users.delete, id=user.id)         # 下面的用例体会自己删除，清理时可能已不存在

        self.assertEqual(users.get(id=user.id).data.name, name)
        users.delete(id=user.id).expect_status(204)
        self.assertEqual(users.get(id=user.id).status_code, 404)
