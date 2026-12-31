# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import datetime
import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase, change_settings
from frappe.utils import add_to_date, now_datetime, nowdate

from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice
from erpnext.projects.doctype.timesheet.timesheet import (
	OverlapError,
	make_sales_invoice,
	sync_single_employee_clockify_to_timesheet,
)
from erpnext.setup.doctype.employee.test_employee import make_employee


class TestTimesheet(unittest.TestCase):
	def setUp(self):
		frappe.db.delete("Timesheet")

	def test_timesheet_base_amount(self):
		emp = make_employee("test_employee_6@salary.com")
		timesheet = make_timesheet(emp, simulate=True, is_billable=1)

		self.assertEqual(timesheet.time_logs[0].base_billing_rate, 50)
		self.assertEqual(timesheet.time_logs[0].base_costing_rate, 20)
		self.assertEqual(timesheet.time_logs[0].base_billing_amount, 100)
		self.assertEqual(timesheet.time_logs[0].base_costing_amount, 40)

	def test_timesheet_billing_amount(self):
		emp = make_employee("test_employee_6@salary.com")
		timesheet = make_timesheet(emp, simulate=True, is_billable=1)

		self.assertEqual(timesheet.total_hours, 2)
		self.assertEqual(timesheet.total_billable_hours, 2)
		self.assertEqual(timesheet.time_logs[0].billing_rate, 50)
		self.assertEqual(timesheet.time_logs[0].billing_amount, 100)
		self.assertEqual(timesheet.total_billable_amount, 100)

	def test_timesheet_billing_amount_not_billable(self):
		emp = make_employee("test_employee_6@salary.com")
		timesheet = make_timesheet(emp, simulate=True, is_billable=0)

		self.assertEqual(timesheet.total_hours, 2)
		self.assertEqual(timesheet.total_billable_hours, 0)
		self.assertEqual(timesheet.time_logs[0].billing_rate, 0)
		self.assertEqual(timesheet.time_logs[0].billing_amount, 0)
		self.assertEqual(timesheet.total_billable_amount, 0)

	def test_sales_invoice_from_timesheet(self):
		emp = make_employee("test_employee_6@salary.com")

		timesheet = make_timesheet(emp, simulate=True, is_billable=1)
		sales_invoice = make_sales_invoice(timesheet.name, "_Test Item", "_Test Customer", currency="INR")
		sales_invoice.due_date = nowdate()
		sales_invoice.submit()
		timesheet = frappe.get_doc("Timesheet", timesheet.name)
		self.assertEqual(sales_invoice.total_billing_amount, 100)
		self.assertEqual(timesheet.status, "Billed")
		self.assertEqual(sales_invoice.customer, "_Test Customer")

		item = sales_invoice.items[0]
		self.assertEqual(item.item_code, "_Test Item")
		self.assertEqual(item.qty, 2.00)
		self.assertEqual(item.rate, 50.00)

	@change_settings("Projects Settings", {"fetch_timesheet_in_sales_invoice": 1})
	def test_timesheet_billing_based_on_project(self):
		emp = make_employee("test_employee_6@salary.com")
		project = frappe.get_value("Project", {"project_name": "_Test Project"})

		timesheet = make_timesheet(
			emp, simulate=True, is_billable=1, project=project, company="_Test Company"
		)
		sales_invoice = create_sales_invoice(do_not_save=True)
		sales_invoice.project = project
		sales_invoice.add_timesheet_data()
		sales_invoice.submit()

		ts = frappe.get_doc("Timesheet", timesheet.name)
		self.assertEqual(ts.per_billed, 100)
		self.assertEqual(ts.time_logs[0].sales_invoice, sales_invoice.name)

	def test_timesheet_time_overlap(self):
		emp = make_employee("test_employee_6@salary.com")

		settings = frappe.get_single("Projects Settings")
		initial_setting = settings.ignore_employee_time_overlap
		settings.ignore_employee_time_overlap = 0
		settings.save()

		update_activity_type("_Test Activity Type")
		timesheet = frappe.new_doc("Timesheet")
		timesheet.employee = emp
		timesheet.append(
			"time_logs",
			{
				"billable": 1,
				"activity_type": "_Test Activity Type",
				"from_time": now_datetime(),
				"to_time": now_datetime() + datetime.timedelta(hours=3),
				"company": "_Test Company",
			},
		)
		timesheet.append(
			"time_logs",
			{
				"billable": 1,
				"activity_type": "_Test Activity Type",
				"from_time": now_datetime(),
				"to_time": now_datetime() + datetime.timedelta(hours=3),
				"company": "_Test Company",
			},
		)

		self.assertRaises(frappe.ValidationError, timesheet.save)

		settings.ignore_employee_time_overlap = 1
		settings.save()
		timesheet.save()  # should not throw an error

		settings.ignore_employee_time_overlap = initial_setting
		settings.save()

	def test_timesheet_not_overlapping_with_continuous_timelogs(self):
		emp = make_employee("test_employee_6@salary.com")

		update_activity_type("_Test Activity Type")
		timesheet = frappe.new_doc("Timesheet")
		timesheet.employee = emp
		timesheet.append(
			"time_logs",
			{
				"billable": 1,
				"activity_type": "_Test Activity Type",
				"from_time": now_datetime(),
				"to_time": now_datetime() + datetime.timedelta(hours=3),
				"company": "_Test Company",
			},
		)
		timesheet.append(
			"time_logs",
			{
				"billable": 1,
				"activity_type": "_Test Activity Type",
				"from_time": now_datetime() + datetime.timedelta(hours=3),
				"to_time": now_datetime() + datetime.timedelta(hours=4),
				"company": "_Test Company",
			},
		)

		timesheet.save()  # should not throw an error

	def test_to_time(self):
		emp = make_employee("test_employee_6@salary.com")
		from_time = now_datetime()

		timesheet = frappe.new_doc("Timesheet")
		timesheet.employee = emp
		timesheet.append(
			"time_logs",
			{
				"billable": 1,
				"activity_type": "_Test Activity Type",
				"from_time": from_time,
				"hours": 2,
				"company": "_Test Company",
			},
		)
		timesheet.save()

		to_time = timesheet.time_logs[0].to_time
		self.assertEqual(to_time, add_to_date(from_time, hours=2, as_datetime=True))

	def test_per_billed_hours(self):
		"""If amounts are 0, per_billed should be calculated based on hours."""
		ts = frappe.new_doc("Timesheet")
		ts.total_billable_amount = 0
		ts.total_billed_amount = 0
		ts.total_billable_hours = 2

		ts.total_billed_hours = 0.5
		ts.calculate_percentage_billed()
		self.assertEqual(ts.per_billed, 25)

		ts.total_billed_hours = 2
		ts.calculate_percentage_billed()
		self.assertEqual(ts.per_billed, 100)

	def test_per_billed_amount(self):
		"""If amounts are > 0, per_billed should be calculated based on amounts, regardless of hours."""
		ts = frappe.new_doc("Timesheet")
		ts.total_billable_hours = 2
		ts.total_billed_hours = 1
		ts.total_billable_amount = 200
		ts.total_billed_amount = 50
		ts.calculate_percentage_billed()
		self.assertEqual(ts.per_billed, 25)

		ts.total_billed_hours = 3
		ts.total_billable_amount = 200
		ts.total_billed_amount = 200
		ts.calculate_percentage_billed()
		self.assertEqual(ts.per_billed, 100)


class TestClockifyTimesheetSync(FrappeTestCase):
	"""Bitsol: Clockify -> Timesheet sync, with the hrms Clockify helpers replaced by a fake"""

	DATE = "2025-06-03"

	def setUp(self):
		frappe.set_user("Administrator")
		# every synced timesheet starts at 00:00, so several projects a day need these settings
		for field in ("ignore_employee_time_overlap", "ignore_user_time_overlap"):
			frappe.db.set_single_value("Projects Settings", field, 1)
		self.employee = make_employee("test_clockify_sync@example.com", company="_Test Company")
		self.projects = {}
		for key in ("clockify-a", "clockify-b"):
			project = frappe.get_doc(
				doctype="Project", project_name=f"_Test {key}", company="_Test Company"
			).insert()
			project.db_set("clockify_project_id", key)
			self.projects[key] = project.name

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def report(self, *project_ids, hours=2):
		return {
			"totals": [{}],
			"groupOne": [
				{
					"_id": project_id,
					"children": [
						{
							"_id": f"task-{project_id}",
							"name": f"Task {project_id}",
							"children": [{"name": "work", "duration": hours * 3600}],
						}
					],
				}
				for project_id in project_ids
			],
		}

	def sync(self, reports, failing_start=()):
		"""reports: workspace id -> report, or an exception to raise"""

		def get_result(workspace_id, *args):
			if isinstance(reports[workspace_id], Exception):
				raise reports[workspace_id]
			return reports[workspace_id]

		with patch.multiple(
			"erpnext.projects.doctype.timesheet.timesheet",
			get_employee_clockify_details=lambda employee: (
				"key",
				"clockify-user",
				list(reports),
				frappe.get_doc("Employee", employee),
				None,
			),
			get_clockify_report_task_id=lambda ws, *args: None if ws in failing_start else f"report-{ws}",
			get_clockify_report_result=get_result,
		):
			return sync_single_employee_clockify_to_timesheet(self.employee, self.DATE)

	def active_timesheets(self):
		timesheets = frappe.get_all(
			"Timesheet",
			filters={"employee": self.employee, "start_date": self.DATE, "docstatus": ["<", 2]},
			fields=["name", "parent_project", "docstatus", "total_hours"],
		)
		by_project = {ts.parent_project: ts for ts in timesheets}
		self.assertEqual(len(by_project), len(timesheets), "duplicate timesheets for a project")
		return by_project

	def test_failed_fetch_keeps_timesheets(self):
		self.assertTrue(self.sync({"ws": self.report("clockify-a", "clockify-b")}))
		frappe.get_doc("Timesheet", self.active_timesheets()[self.projects["clockify-a"]].name).submit()
		before = self.active_timesheets()
		self.assertEqual(len(before), 2)

		# not ready or an error status, a network error, an unexpected body
		for failure in (None, ConnectionError("down"), {"message": "Too many requests"}):
			with self.subTest(failure=failure):
				self.assertFalse(self.sync({"ws": failure}))
				self.assertEqual(self.active_timesheets(), before)

		# the report could not even be requested
		self.assertFalse(self.sync({"ws": self.report()}, failing_start=("ws",)))
		self.assertEqual(self.active_timesheets(), before)

	def test_one_failed_workspace_updates_but_does_not_cancel(self):
		self.sync({"ws1": self.report("clockify-a"), "ws2": self.report("clockify-b")})

		self.assertFalse(self.sync({"ws1": self.report("clockify-a", hours=5), "ws2": None}))

		active = self.active_timesheets()
		self.assertEqual(active[self.projects["clockify-a"]].total_hours, 5)
		self.assertEqual(active[self.projects["clockify-b"]].total_hours, 2)

	def test_entries_removed_from_clockify_still_cancel(self):
		self.sync({"ws": self.report("clockify-a", "clockify-b")})

		self.assertTrue(self.sync({"ws": self.report("clockify-a")}))
		self.assertEqual(list(self.active_timesheets()), [self.projects["clockify-a"]])

		# a successful report without entries, with and without the groupOne key
		self.assertTrue(self.sync({"ws": {"totals": []}}))
		self.assertEqual(self.active_timesheets(), {})
		self.sync({"ws": self.report("clockify-a")})
		self.assertTrue(self.sync({"ws": self.report()}))
		self.assertEqual(self.active_timesheets(), {})

	def test_failed_save_keeps_existing_timesheet(self):
		for submitted in (False, True):
			with self.subTest(submitted=submitted):
				self.sync({"ws": self.report("clockify-a")})
				if submitted:
					frappe.get_doc(
						"Timesheet", self.active_timesheets()[self.projects["clockify-a"]].name
					).submit()
				before = self.active_timesheets()

				with patch(
					"erpnext.projects.doctype.timesheet.timesheet.Timesheet.before_save",
					side_effect=frappe.ValidationError("cannot save"),
					create=True,
				):
					self.assertFalse(self.sync({"ws": self.report("clockify-a", hours=5)}))

				self.assertEqual(self.active_timesheets(), before)

	def test_refused_cancel_keeps_submitted_timesheet(self):
		self.sync({"ws": self.report("clockify-a")})
		frappe.get_doc("Timesheet", self.active_timesheets()[self.projects["clockify-a"]].name).submit()
		before = self.active_timesheets()

		# more hours, zero hours and no entries at all; links are checked after the status is written
		for report in (
			self.report("clockify-a", hours=5),
			self.report("clockify-a", hours=0),
			self.report(),
		):
			with (
				self.subTest(report=report),
				patch(
					"erpnext.projects.doctype.timesheet.timesheet.Timesheet.check_no_back_links_exist",
					side_effect=frappe.LinkExistsError("linked to a Salary Slip"),
				) as check_links,
			):
				self.assertFalse(self.sync({"ws": report}))
				check_links.assert_called_once()
				self.assertEqual(self.active_timesheets(), before)

	def test_failed_task_creation_keeps_existing_timesheet(self):
		self.sync({"ws": self.report("clockify-a")})
		before = self.active_timesheets()

		report = self.report("clockify-a", hours=1)
		report["groupOne"][0]["children"].append(
			{"_id": "task-new", "name": "New task", "children": [{"name": "work", "duration": 6 * 3600}]}
		)
		with patch(
			"erpnext.projects.doctype.task.task.Task.validate",
			side_effect=frappe.ValidationError("invalid task"),
		):
			self.assertFalse(self.sync({"ws": report}))
			self.assertEqual(self.active_timesheets(), before)

			# still updated when the entries that can be saved add up to more hours
			report["groupOne"][0]["children"][0]["children"][0]["duration"] = 3 * 3600
			self.assertFalse(self.sync({"ws": report}))
			self.assertEqual(self.active_timesheets()[self.projects["clockify-a"]].total_hours, 3)

		self.assertTrue(self.sync({"ws": report}))
		self.assertEqual(self.active_timesheets()[self.projects["clockify-a"]].total_hours, 9)


def make_timesheet(
	employee,
	simulate=False,
	is_billable=0,
	activity_type="_Test Activity Type",
	project=None,
	task=None,
	company=None,
):
	update_activity_type(activity_type)
	timesheet = frappe.new_doc("Timesheet")
	timesheet.employee = employee
	timesheet.company = company or "_Test Company"
	timesheet_detail = timesheet.append("time_logs", {})
	timesheet_detail.is_billable = is_billable
	timesheet_detail.activity_type = activity_type
	timesheet_detail.from_time = now_datetime()
	timesheet_detail.hours = 2
	timesheet_detail.to_time = timesheet_detail.from_time + datetime.timedelta(hours=timesheet_detail.hours)
	timesheet_detail.project = project
	timesheet_detail.task = task

	for data in timesheet.get("time_logs"):
		if simulate:
			while True:
				try:
					timesheet.save(ignore_permissions=True)
					break
				except OverlapError:
					data.from_time = data.from_time + datetime.timedelta(minutes=10)
					data.to_time = data.from_time + datetime.timedelta(hours=data.hours)
		else:
			timesheet.save(ignore_permissions=True)

	timesheet.submit()

	return timesheet


def update_activity_type(activity_type):
	activity_type = frappe.get_doc("Activity Type", activity_type)
	activity_type.billing_rate = 50.0
	activity_type.costing_rate = 20.0
	activity_type.save(ignore_permissions=True)
