import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
logger = logging.getLogger(__name__)

def send_procedure_received_email(procedure):

    recipient = procedure.sender_email

    if not recipient:
        return False

    context = {
        "sender_name": procedure.sender_name or "usuario",
        "procedure_code": procedure.code,
        "subject": procedure.subject,
        "status": procedure.get_status_display(),
    }

    text_body = (
        f"Estimado(a) {context['sender_name']}:\n\n"
        "Confirmamos la recepción de su solicitud.\n\n"
        f"Código de trámite: {procedure.code}\n"
        f"Asunto: {procedure.subject}\n"
        f"Estado: {procedure.get_status_display()}\n\n"
        "Conserve este mensaje para futuras consultas.\n\n"
        "Mesa de Partes"
    )

    html_body = render_to_string(
        "emails/procedure_received.html",
        context,
    )

    try:
        email = EmailMultiAlternatives(
            subject=f"Solicitud recibida — {procedure.code}",
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        )
        email.attach_alternative(html_body, "text/html")
        email.send(fail_silently=False)
        return True
    except Exception:
        logger.exception(
            "Error enviando correo de recepción del trámite %s",
            procedure.pk,
        )
        return False

def send_procedure_notification_email(procedure):

    recipient = "arbitraje2@camarahuancayo.org.pe"

    context = {
        "sender_name": procedure.sender_name or "No especificado",
        "sender_email": procedure.sender_email or "No especificado",
        "procedure_code": procedure.code,
        "subject": procedure.subject,
        "status": procedure.get_status_display(),
        "created_at": timezone.localtime(
            procedure.created_at
        ).strftime("%d/%m/%Y %H:%M"),
    }

    text_body = (
        "Se ha recibido una nueva solicitud.\n\n"
        f"Código: {procedure.code}\n"
        f"Solicitante: {context['sender_name']}\n"
        f"Correo: {context['sender_email']}\n"
        f"Asunto: {procedure.subject}\n"
        f"Estado: {context['status']}\n"
        f"Fecha: {context['created_at']}\n\n"
        "Ingrese al sistema de Gestión Arbitral para revisar la solicitud."
    )

    html_body = render_to_string(
        "emails/procedure_notification.html",
        context,
    )

    try:
        email = EmailMultiAlternatives(
            subject=f"🔔 Nueva solicitud recibida — {procedure.code}",
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        )

        email.attach_alternative(html_body, "text/html")
        email.send(fail_silently=False)

        return True

    except Exception:
        logger.exception(
            "Error notificando nueva solicitud. Trámite: %s",
            procedure.pk,
        )
        return False

def send_procedure_evaluated_email(procedure, evaluation, payment):
    recipient = procedure.sender_email
    if not recipient:
        return False

    tracking_url = (
        f"{settings.FRONTEND_URL.rstrip('/')}/seguimiento-solicitud"
    )

    context = {
        "sender_name": procedure.sender_name or "usuario",
        "procedure_code": procedure.code,
        "evaluation_result": evaluation.get_result_display(),
        "observation": evaluation.observation,
        "status": procedure.get_status_display(),
        "payment_amount": payment.amount,
        "tracking_url": tracking_url,
    }

    text_body = (
        f"Estimado(a) {context['sender_name']}:\n\n"
        "La evaluación de su solicitud ha sido registrada.\n\n"
        f"Código de solicitud: {procedure.code}\n"
        f"Resultado: {context['evaluation_result']}\n"
        f"Estado: {context['status']}\n"
        f"Monto del pago: S/ {payment.amount}\n\n"
        f"Seguimiento: {tracking_url}\n\n"
        "El documento PDF de la respuesta podrá descargarse desde el "
        "seguimiento cuando el pago haya sido confirmado.\n\n"
        "Mesa de Partes"
    )

    try:
        email = EmailMultiAlternatives(
            subject=f"Respuesta a su solicitud — {procedure.code}",
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        )
        email.attach_alternative(
            render_to_string(
                "emails/procedure_evaluated.html",
                context,
            ),
            "text/html",
        )
        email.send(fail_silently=False)
        return True
    except Exception:
        logger.exception(
            "Error notificando la evaluación del trámite %s",
            procedure.pk,
        )
        return False

def send_account_created_email(user, temporary_password):

    context = {
        "full_name": f"{user.first_name} {user.last_name}",
        "username": user.username,
        "temporary_password": temporary_password,
        "login_url": f"{settings.FRONTEND_URL}",
    }

    html_content = render_to_string(
        "emails/user/account_created.html",
        context
    )

    text_content = f"""
    Hola {user.first_name},

    Tu cuenta ha sido creada satisfactoriamente.

    Usuario: {user.username}
    Contraseña temporal: {temporary_password}

    Ingresa al sistema:
    {context['login_url']}

    Recuerda cambiar tu contraseña al ingresar por primera vez.
    """

    email = EmailMultiAlternatives(
        subject="Bienvenido al Sistema de Gestión Arbitral",
        body=text_content,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )

    email.attach_alternative(html_content, "text/html")

    email.send(fail_silently=False)