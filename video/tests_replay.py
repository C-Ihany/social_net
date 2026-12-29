"""Rediffusion d'un live : enregistrée sur disque, préparée à la fin, publiée si l'hôte le décide,
effacée après 30 jours."""
import base64
import os
import shutil
import subprocess
import tempfile
from datetime import timedelta
from unittest import skipUnless

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from account.models import Account
from notification.models import Notification
from video import replay
from video.models import LiveRoom


def mk(name):
    return Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')


def b64(size, fill=b'v'):
    return base64.b64encode(fill * size).decode()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix='vazimba-test-live-'))
class ReplayTests(TestCase):
    def setUp(self):
        self.host, self.fan = mk('hote'), mk('fan')
        self.room = LiveRoom.objects.create(host=self.host, title='Finale', status=LiveRoom.STATUS_ENDED,
                                            ended_at=timezone.now())
        replay._recordings.clear()
        self.root = tempfile.mkdtemp(prefix='vazimba-test-rec-')
        self._root, replay.ROOT = replay.ROOT, self.root
        self.addCleanup(self._restore)

    def _restore(self):
        replay.ROOT = self._root
        shutil.rmtree(self.root, ignore_errors=True)

    def record(self, segments=(40_000,)):
        rid = str(self.room.pk)
        for size in segments:
            replay.write(rid, b64(size // 2), True, 'video/webm;codecs=vp8,opus')
            replay.write(rid, b64(size // 2), False, 'video/webm;codecs=vp8,opus')
        state = replay._recordings.pop(rid)
        state['file'].close()
        replay._finalize(rid, replay._dir(rid), state['ext'])     # sans fil d'exécution, pour le test
        self.room.refresh_from_db()

    def test_chunks_go_to_disk_one_file_per_stream(self):
        rid = str(self.room.pk)
        replay.write(rid, b64(100), False, 'video/webm')            # avant tout début de flux : ignoré
        self.assertNotIn(rid, replay._recordings)
        replay.write(rid, b64(100), True, 'video/webm')
        replay.write(rid, b64(100), False, 'video/webm')
        replay.write(rid, b64(100), True, 'video/webm')             # l'hôte a relancé son enregistreur
        replay._recordings[rid]['file'].flush()
        self.assertEqual(sorted(os.listdir(replay._dir(rid))), ['seg_0001.webm', 'seg_0002.webm'])
        self.assertEqual(os.path.getsize(os.path.join(replay._dir(rid), 'seg_0001.webm')), 200)

    def test_recording_stops_at_the_cap(self):
        rid = str(self.room.pk)
        replay.write(rid, b64(100), True, 'video/webm')
        replay._recordings[rid]['started'] -= replay.MAX_SECONDS + 1
        replay.write(rid, b64(100), False, 'video/webm')
        self.assertTrue(replay._recordings[rid]['full'])
        self.assertEqual(replay._recordings[rid]['bytes'], 100)

    def test_end_of_live_leaves_a_private_draft_and_tells_the_host(self):
        self.record()
        self.assertEqual(self.room.replay_status, LiveRoom.REPLAY_DRAFT)
        self.assertTrue(self.room.replay_file.name.startswith('live_replays/'))
        self.assertFalse(os.path.exists(replay._dir(self.room.pk)))
        self.assertGreater(self.room.replay_expires_at, timezone.now() + timedelta(days=29))
        notif = Notification.objects.get(target=self.host)
        self.assertEqual(notif.redirect_url, reverse('video:replay', args=[self.room.pk]))
        from notification.verbs import localize_verb
        self.assertIn('La rediffusion de « Finale » est prête', localize_verb(notif.verb))
        # l'hôte la voit, pas les autres
        self.client.force_login(self.host)
        page = self.client.get(reverse('video:replay', args=[self.room.pk]))
        self.assertContains(page, 'Publier la rediffusion')
        self.assertContains(page, self.room.replay_file.url)
        self.assertContains(self.client.get(reverse('video:live-list')), 'Voir et décider')
        self.client.force_login(self.fan)
        self.assertEqual(self.client.get(reverse('video:replay', args=[self.room.pk])).status_code, 404)

    def test_nothing_usable_leaves_no_replay(self):
        self.record(segments=(2_000,))
        self.assertEqual(self.room.replay_status, '')
        self.assertFalse(self.room.replay_file)
        self.assertFalse(Notification.objects.exists())

    def act(self, action, user=None):
        self.client.force_login(user or self.host)
        return self.client.post(reverse('video:replay-action', args=[self.room.pk]), {'action': action})

    def test_host_publishes_then_everyone_can_watch(self):
        self.record()
        self.assertEqual(self.act('publish', self.fan).status_code, 404)       # seul l'hôte décide
        self.act('publish')
        self.client.force_login(self.fan)
        self.assertContains(self.client.get(reverse('video:live-list')), 'Finale')
        self.assertEqual(self.client.get(reverse('video:replay', args=[self.room.pk])).status_code, 200)
        # l'ancien lien du live mène à la rediffusion
        self.assertRedirects(self.client.get(reverse('video:live-room', args=[self.room.pk])),
                             reverse('video:replay', args=[self.room.pk]))
        self.act('unpublish')
        self.client.force_login(self.fan)
        self.assertEqual(self.client.get(reverse('video:replay', args=[self.room.pk])).status_code, 404)

    def test_delete_removes_the_file(self):
        self.record()
        path = self.room.replay_file.path
        self.assertTrue(os.path.exists(path))
        self.act('delete')
        self.room.refresh_from_db()
        self.assertFalse(os.path.exists(path))
        self.assertEqual((self.room.replay_status, bool(self.room.replay_file)), ('', False))

    def test_replay_expires_after_thirty_days(self):
        self.record()
        self.act('publish')
        path = self.room.replay_file.path
        LiveRoom.objects.filter(pk=self.room.pk).update(replay_expires_at=timezone.now() - timedelta(minutes=1))
        self.client.force_login(self.fan)
        self.assertEqual(self.client.get(reverse('video:replay', args=[self.room.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('video:live-list')), 'Finale')
        self.assertEqual(replay.purge(), 1)
        self.assertFalse(os.path.exists(path))

    def test_private_group_replay_stays_with_members(self):
        from group.models import Group, GroupMembership
        club = Group.objects.create(name='Club privé', creator=self.host, privacy=Group.PRIVATE)
        GroupMembership.objects.create(group=club, user=self.host, role='admin')
        LiveRoom.objects.filter(pk=self.room.pk).update(group=club)
        self.record()
        self.act('publish')
        self.client.force_login(self.fan)
        self.assertEqual(self.client.get(reverse('video:replay', args=[self.room.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('video:live-list')), 'Finale')

    @skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg absent')
    def test_real_segments_are_joined_into_one_seekable_video(self):
        folder = tempfile.mkdtemp(prefix='vazimba-test-seg-')
        self.addCleanup(shutil.rmtree, folder, True)
        for i, color in enumerate(('red', 'blue'), 1):
            subprocess.run(['ffmpeg', '-y', '-f', 'lavfi', '-i', f'color=c={color}:s=320x240:r=15', '-f', 'lavfi',
                            '-i', 'sine=frequency=440', '-t', '4', '-c:v', 'libvpx', '-b:v', '300k', '-c:a', 'libopus',
                            os.path.join(folder, f'seg_{i:04d}.webm')], capture_output=True, check=True)
        out, duration = replay.assemble(folder, 'webm')
        self.assertTrue(out.endswith('replay.webm'))
        self.assertIn(duration, (7, 8, 9))


class UnavailablePageTests(TestCase):
    """Un live introuvable ou effacé affiche une page qui l'explique, pas l'erreur 404 nue."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        U = get_user_model()
        self.host = U.objects.create_user(email='h2@test.mg', username='hote2', password='x')
        self.fan = U.objects.create_user(email='f2@test.mg', username='fan2', password='x')
        self.client.force_login(self.fan)

    def test_unknown_live_and_replay(self):
        for name in ('video:live-room', 'video:replay'):
            r = self.client.get(reverse(name, args=[999999]))
            self.assertEqual(r.status_code, 404)
            self.assertTemplateUsed(r, 'video/unavailable.html')

    def test_ended_live_without_replay(self):
        room = LiveRoom.objects.create(host=self.host, title='Fini', status=LiveRoom.STATUS_ENDED)
        for name in ('video:live-room', 'video:replay'):
            r = self.client.get(reverse(name, args=[room.pk]))
            self.assertEqual(r.status_code, 404)
            self.assertContains(r, 'plus disponible', status_code=404)
