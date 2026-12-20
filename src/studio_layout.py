"""Choose editor panes for the current task and remember explicit View choices."""


class Layout:
    def __init__(self, app):
        self.app = app
        self.mode = None
        saved = app.history.get('panes', {})
        self.choices = saved if isinstance(saved, dict) else {}
        self.names = {app.side: 'files', app.right: 'target', app.lower: 'output'}

    def change(self, widget):
        self.app.toggle_panel(widget)
        if self.mode and widget in self.names:
            self.choices[self.mode + '/' + self.names[widget]] = self.app.visible(widget)

    def enter(self, activity):
        app = self.app
        project = app.session.project
        mode = ('project/' if project else 'file/') + activity
        if mode == self.mode:
            return
        self.mode = mode
        debugging = activity == 'debug'
        if debugging:
            app.locals_panel.pack(side='bottom', fill='x', before=app.target_view)
        else:
            app.locals_panel.pack_forget()
        app.file_heading.configure(text='PROJECT EXPLORER' if project else 'OPEN FILES')
        app.files.configure(height=4 if project else 10)
        if project:
            app.files.pack_forget()
            app.project_tools.pack(side='bottom', fill='x')
            app.explorer.pack(fill='both', expand=True)
            app.input_button.pack_forget()
        else:
            app.project_tools.pack_forget()
            app.explorer.pack_forget()
            app.files.pack(fill='x', pady=(0, 15))
            app.input_button.pack(fill='x', pady=4)
        defaults = {'files': True, 'target': project or activity in ('debug', 'run'),
                    'output': project or activity != 'edit'}
        for widget, key in self.names.items():
            choice = self.choices.get(mode + '/' + key)
            if type(choice) is not bool:
                choice = defaults[key]
            if app.visible(widget) != choice:
                app.toggle_panel(widget)

    def reset(self):
        self.choices.clear()
        self.mode = None
