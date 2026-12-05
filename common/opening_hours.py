"""Shared nominal opening calendar for bookings, analytics and demand features.

Dates and naive datetimes use the Makerspace local time convention (London, ON).
The calendar matches the original ML synthetic calendar, not verified real lab hours.
"""
from datetime import time, timedelta

OPENING_HOURS_DESCRIPTION = (
    'Mon–Fri 08:00–22:00 (14 h); Sat–Sun 10:00–18:00 (8 h); '
    'closed Dec 24–Jan 2 inclusive. All times are Makerspace local time (London, ON).'
)


def is_closed(day):
    return (day.month == 12 and day.day >= 24) or (day.month == 1 and day.day <= 2)


def opening_window(day):
    """Return local (open, close) times or None for a closed day."""
    if is_closed(day):
        return None
    return (time(10), time(18)) if day.weekday() >= 5 else (time(8), time(22))


def opening_hours(day):
    """Nominal capacity of one machine on this calendar day, in hours."""
    window = opening_window(day)
    return window[1].hour - window[0].hour if window else 0


def total_opening_hours(start, stop):
    """Nominal capacity of one machine on [start, stop), both date objects."""
    if stop < start:
        raise ValueError('The capacity date range is reversed.')
    return sum(opening_hours(start + timedelta(days=i)) for i in range((stop - start).days))


def validate_booking_window(start, end):
    """Raise ValueError unless a positive interval lies within one open day.

    A reservation can end exactly at closing, but cannot span closed hours.
    Does not validate whether the reservation is in the future; the DB clock does that.
    """
    if start >= end:
        raise ValueError('End time must be later than start time.')
    if start.date() != end.date():
        raise ValueError('Reservations must start and end on the same day. Book each day separately.')
    window = opening_window(start.date())
    if window is None:
        raise ValueError('The Makerspace is closed Dec 24 through Jan 2. Choose another date.')
    if start.time() < window[0] or end.time() > window[1]:
        raise ValueError(f'Choose a time within opening hours: {window[0]:%H:%M}–{window[1]:%H:%M}.')
