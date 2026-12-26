import unittest
from pathlib import Path

CORE_TEMPLATES = (
    'attack.png', 'attack2.png', 'builder.png', 'gbuilder.png', 'exit.png', 'okay.png',
    'returnhome.png', 'chestclaim.png', 'chestcontinue.png', 'reload.png', 'reload2.png',
    'claim_btn.png', 'dailyreward_x.png', 'needgold_x.png', 'buildtile.png', 'settings.png',
    'changeuser.png', 'boat.png', 'nboat.png', 'multiupgrade.png', 'upgrademore.png',
    'addwall.png', 'removewall.png', 'edrag.png', 'earthquake.png', 'valkyrie.png',
    'babydragon.png', 'breturnhome.png', 'collect.png', 'bclock.png', 'clockboost.png',
    'boost.png', 'bstar.png', 'bbstar.png', 'battlemachine.png', 'flyingmachine.png',
    'farmbattle.png', 'findnow.png', 'rankedattackconfirm.png', 'rankedbattle.png',
)


class TemplateAssetTests(unittest.TestCase):
    def test_core_templates_exist_for_every_supported_aspect(self):
        root = Path(__file__).resolve().parent.parent / 'templates'
        for aspect in ('16_9', '16_10'):
            missing = [name for name in CORE_TEMPLATES if not (root / aspect / name).is_file()]
            self.assertEqual(missing, [], f'{aspect} missing templates: {missing}')


if __name__ == '__main__':
    unittest.main()
