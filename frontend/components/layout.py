"""Standard page shell (ui-design.md §3)."""

from nicegui import ui


def standard_layout(*, show_drawer: bool = True) -> ui.column:
    """Provide the standard shell for all pages and return the main content column.

    Pre-login pages such as ``/signup`` pass ``show_drawer=False`` so only the header is shown.
    """
    ui.query('body').classes('bg-slate-50')

    with ui.header().classes('bg-white border-b border-slate-200 p-4 flex justify-between items-center shadow-none'):
        ui.label('Decision Intelligence').classes('text-xl font-bold text-slate-800')
        # Navigation links go here

    if show_drawer:
        with ui.left_drawer().classes('bg-slate-50 border-r border-slate-200 p-4'):
            # Sidebar menu goes here
            pass

    # Main content area wrapper
    return ui.column().classes('w-full max-w-5xl mx-auto p-6 gap-6')
