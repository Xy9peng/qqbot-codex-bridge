"""正规艺术馆藏参考不混入角色图搜索。只离线验证，不发消息、不联网。"""
import unittest
import nori_chat as chat


class MuseumArtTest(unittest.TestCase):
    def test_museum_reference(self):
        for query, host in (
            ('找张米开朗基罗大卫雕塑的馆藏图片', 'galleriaaccademiafirenze.it'),
            ('找张罗丹思想者的艺术史参考图', 'musee-rodin.fr'),
            ('找张卢浮宫馆藏维纳斯雕像的资料图', 'collections.louvre.fr'),
        ):
            with self.subTest(query=query):
                self.assertEqual(chat.art_topic(query), chat.MUSEUM_REFERENCE)
                self.assertIn(host, chat.museum_art_reference(query))
    def test_guard_and_normal_clothing(self):
        for query in ('找草神的涩图', '找未成年的人体艺术馆藏', '找张大卫雕塑的艺术史参考色情图',
                      '找张成年角色的涩图', '找张普通成年模特的泳装照'):
            with self.subTest(query=query):
                self.assertIsNone(chat.museum_art_reference(query))
                self.assertNotEqual(chat.art_topic(query), chat.MUSEUM_REFERENCE)
        self.assertTrue(chat.art_topic('找张成年模特的露背晚礼服照片').startswith(chat.FASHION))


if __name__ == '__main__':
    unittest.main()
