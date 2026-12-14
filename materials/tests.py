from datetime import timedelta

from django.contrib.auth.models import Group
from django.core import mail
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from materials.models import Course, Material
from materials.tasks import send_course_update_notification
from users.models import Subscriptions, User


class CourseAndMaterialPermissionTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@example.com", password="pass12345"
        )
        self.other = User.objects.create_user(
            email="other@example.com", password="pass12345"
        )
        self.moderator = User.objects.create_user(
            email="moderator@example.com", password="pass12345"
        )
        self.moderator.groups.add(Group.objects.create(name="Модераторы"))

        self.course = Course.objects.create(name="Курс владельца", owner=self.owner)
        self.material = Material.objects.create(
            name="Урок владельца", course=self.course, owner=self.owner
        )

    def test_anonymous_cannot_create_or_delete(self):
        self.assertEqual(
            self.client.post("/courses/", {"name": "курс"}).status_code, 401
        )
        self.assertEqual(
            self.client.post(
                "/courses/materials/create/", {"name": "урок"}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.delete(f"/courses/{self.course.id}/").status_code, 401
        )
        self.assertEqual(
            self.client.delete(
                f"/courses/materials/delete/{self.material.id}/"
            ).status_code,
            401,
        )

    def test_owner_can_read_update_and_delete_own_objects(self):
        self.client.force_authenticate(self.owner)

        self.assertEqual(self.client.get("/courses/").status_code, 200)
        self.assertEqual(len(self.client.get("/courses/").json()["results"]), 1)
        self.assertEqual(
            self.client.get(f"/courses/{self.course.id}/").status_code, 200
        )
        self.assertEqual(self.client.get("/courses/materials/").status_code, 200)
        self.assertEqual(
            self.client.get(f"/courses/materials/{self.material.id}/").status_code,
            200,
        )

        response = self.client.patch(
            f"/courses/{self.course.id}/", {"name": "Новое имя"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["owner"], self.owner.id)

        response = self.client.patch(
            f"/courses/materials/update/{self.material.id}/", {"name": "Новый урок"}
        )
        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            self.client.delete(f"/courses/{self.course.id}/").status_code, 204
        )

    def test_create_sets_current_user_as_owner(self):
        self.client.force_authenticate(self.other)

        response = self.client.post("/courses/", {"name": "Мой курс"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Course.objects.get(pk=response.json()["id"]).owner, self.other)

        response = self.client.post(
            "/courses/materials/create/",
            {"name": "Мой урок", "course": self.course.id},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            Material.objects.get(pk=response.json()["id"]).owner, self.other
        )

    def test_user_can_read_foreign_courses_but_not_foreign_materials(self):
        self.client.force_authenticate(self.other)

        # Курсы видны всем авторизованным пользователям (нужно для подписок).
        self.assertEqual(
            self.client.get(f"/courses/{self.course.id}/").status_code, 200
        )
        self.assertEqual(
            [course["id"] for course in self.client.get("/courses/").json()["results"]],
            [self.course.id],
        )

        # Материалы по-прежнему доступны только владельцу или модератору.
        self.assertEqual(
            self.client.get(f"/courses/materials/{self.material.id}/").status_code,
            404,
        )
        self.assertEqual(self.client.get("/courses/materials/").json()["results"], [])

    def test_user_cannot_update_or_delete_foreign_objects(self):
        self.client.force_authenticate(self.other)

        self.assertEqual(
            self.client.patch(
                f"/courses/{self.course.id}/", {"name": "Взлом"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                f"/courses/materials/update/{self.material.id}/",
                {"name": "Взлом"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(f"/courses/{self.course.id}/").status_code, 404
        )
        self.assertEqual(
            self.client.delete(
                f"/courses/materials/delete/{self.material.id}/"
            ).status_code,
            404,
        )

    def test_moderator_can_read_and_edit_any_but_not_create_or_delete(self):
        self.client.force_authenticate(self.moderator)

        self.assertEqual(len(self.client.get("/courses/").json()["results"]), 1)
        self.assertEqual(
            self.client.get(f"/courses/{self.course.id}/").status_code, 200
        )
        self.assertEqual(
            self.client.get(f"/courses/materials/{self.material.id}/").status_code,
            200,
        )

        self.assertEqual(
            self.client.patch(
                f"/courses/{self.course.id}/", {"name": "Правка модератора"}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/courses/materials/update/{self.material.id}/",
                {"name": "Правка модератора"},
            ).status_code,
            200,
        )

        self.assertEqual(
            self.client.post("/courses/", {"name": "Нельзя"}).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                "/courses/materials/create/", {"name": "Нельзя"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/courses/{self.course.id}/").status_code, 403
        )
        self.assertEqual(
            self.client.delete(
                f"/courses/materials/delete/{self.material.id}/"
            ).status_code,
            403,
        )


class CourseUpdateNotificationTaskTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="task-owner@example.com", password="pass12345"
        )
        self.course = Course.objects.create(name="Курс для рассылки", owner=self.owner)

    def test_sends_emails_to_active_subscribers(self):
        sub1 = User.objects.create_user(
            email="sub1@example.com", password="pass12345", is_active=True
        )
        sub2 = User.objects.create_user(
            email="sub2@example.com", password="pass12345", is_active=True
        )
        inactive = User.objects.create_user(
            email="inactive-sub@example.com", password="pass12345", is_active=False
        )
        Subscriptions.objects.create(user=sub1, course=self.course)
        Subscriptions.objects.create(user=sub2, course=self.course)
        Subscriptions.objects.create(user=inactive, course=self.course)

        result = send_course_update_notification(self.course.id)

        self.assertEqual(result, "Отправлено писем: 2")
        self.assertEqual(len(mail.outbox), 2)
        recipients = {msg.to[0] for msg in mail.outbox}
        self.assertEqual(recipients, {sub1.email, sub2.email})
        self.assertTrue(all(self.course.name in msg.subject for msg in mail.outbox))

    def test_no_subscribers_sends_nothing(self):
        result = send_course_update_notification(self.course.id)

        self.assertEqual(result, "Нет подписчиков")
        self.assertEqual(len(mail.outbox), 0)

    def test_missing_course_returns_message(self):
        result = send_course_update_notification(999999)

        self.assertEqual(result, "Курс не найден")
        self.assertEqual(len(mail.outbox), 0)


class CourseUpdateNotificationAPITests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="notify-owner@example.com", password="pass12345"
        )
        self.subscriber = User.objects.create_user(
            email="notify-sub@example.com", password="pass12345"
        )
        self.course = Course.objects.create(name="Курс уведомлений", owner=self.owner)
        self.material = Material.objects.create(
            name="Урок уведомлений", course=self.course, owner=self.owner
        )
        Subscriptions.objects.create(user=self.subscriber, course=self.course)
        self.client.force_authenticate(self.owner)

    def test_course_update_notifies_subscribers_via_on_commit(self):
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.patch(
                f"/courses/{self.course.id}/", {"name": "Курс обновлен"}
            )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(callbacks), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.subscriber.email])
        self.assertIn("Курс обновлен", mail.outbox[0].subject)

    def test_material_update_sends_notification_if_course_not_updated_over_4_hours(
        self,
    ):
        Course.objects.filter(pk=self.course.pk).update(
            updated_at=timezone.now() - timedelta(hours=5)
        )
        old_updated_at = Course.objects.get(pk=self.course.pk).updated_at

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.patch(
                f"/courses/materials/update/{self.material.id}/",
                {"name": "Урок обновлен"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(callbacks), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.course.refresh_from_db()
        self.assertGreater(self.course.updated_at, old_updated_at)

    def test_material_update_does_not_notify_if_course_updated_within_4_hours(self):
        # После создания/обновления курс считается свежим (updated_at ~ now)
        Course.objects.filter(pk=self.course.pk).update(updated_at=timezone.now())

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.patch(
                f"/courses/materials/update/{self.material.id}/",
                {"name": "Урок без рассылки"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(callbacks), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_material_update_after_recent_course_update_does_not_notify(self):
        # Прямое обновление курса всегда шлет уведомление и обновляет updated_at
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(f"/courses/{self.course.id}/", {"name": "Свежий курс"})
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.patch(
                f"/courses/materials/update/{self.material.id}/",
                {"name": "Урок после курса"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(callbacks), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_course_update_with_no_subscribers_sends_no_emails(self):
        Subscriptions.objects.filter(course=self.course).delete()

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.patch(
                f"/courses/{self.course.id}/", {"name": "Курс без подписчиков"}
            )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(callbacks), 1)
        self.assertEqual(len(mail.outbox), 0)
